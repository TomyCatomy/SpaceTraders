"""plan_route: the Dijkstra planner over waypoints, flight modes and fuel."""
import heapq
import itertools
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Mapping

from actors.routing.formulas import FUEL_UNIT, PLANNED_MODES, distance, fuel_cost, travel_seconds
from actors.routing.route import Route
from actors.routing.search import Cost, Label, Leave, _departures, _route


def plan_route(coords: Mapping[str, tuple[int, int]], start: str, dest: str, fuel: int, fuel_capacity: int,
               speed: int, fuel_stations: Iterable[str] = (), ignore_fuel: bool = False, arrival_fuel: int = 0,
               modes: Iterable[str] = ("CRUISE",), cargo_fuel: int = 0, cargo_room: int = 0) -> Route | None:
    """
    The best route from `start` (with `fuel` in the tank) to `dest` that arrives with at least `arrival_fuel` in the
    tank, or None if there is none. A ship already at `dest` needs no route, whatever it has in the tank.

    `fuel_stations` are the waypoints that sell fuel. `modes` are the flight modes allowed per hop (any of
    PLANNED_MODES: CRUISE, BURN, DRIFT). A ship with `fuel_capacity` 0 has no fuel constraint, never refuels and only
    cruises (whether such a ship may BURN is not known). `ignore_fuel=True` plans as if the tank were bottomless (hop
    fuel costs are still reported; CRUISE, and BURN if allowed, never DRIFT; no arrival reserve): if that route
    happens to fit the fuel on board, it is optimal without knowing where fuel is sold.

    Cargo fuel: `cargo_fuel` FUEL units are in the hold already and `cargo_room` more would fit. At the first fuel
    station the route stops at, the search fills the hold with FUEL; where fuel is not sold it may move whole units
    from the hold into the tank. The purchase is free in the search and then cut to what the route uses
    (`_cut_purchase`), so a route with cargo fuel is never slower than one without. A tank smaller than one FUEL
    unit (`FUEL_UNIT`) does not use cargo fuel.
    """
    modes = _checked_modes(modes)
    if start not in coords or dest not in coords:
        return None
    if start == dest:
        return Route(hops=[])
    unconstrained = ignore_fuel or fuel_capacity <= 0
    if unconstrained:
        modes, arrival_fuel = _unconstrained_modes(modes, fuel_capacity), 0
    if unconstrained or fuel_capacity < FUEL_UNIT:
        cargo_fuel, cargo_room = 0, 0
    search = _RouteSearch(coords, dest, frozenset(fuel_stations), fuel_capacity, speed, modes, unconstrained,
                          cargo_fuel + cargo_room, arrival_fuel)
    return search.run((start, 0 if unconstrained else fuel, cargo_fuel, cargo_room == 0))


def _unconstrained_modes(modes: tuple[str, ...], fuel_capacity: int) -> tuple[str, ...]:
    """Without a fuel constraint DRIFT is only slower. A tankless ship (a probe) cruises: it is not known whether the
    game lets one BURN (unchecked live), and CRUISE costs it nothing either."""
    fast = tuple(m for m in modes if m != "DRIFT")
    return fast if fuel_capacity > 0 and fast else ("CRUISE",)


def _checked_modes(modes: Iterable[str]) -> tuple[str, ...]:
    """The modes in planning order (CRUISE, BURN, DRIFT: on equal cost, the earlier mode's hop wins)."""
    wanted = set(modes)
    if not wanted or not wanted <= set(PLANNED_MODES):
        raise ValueError(f"cannot plan with flight modes {sorted(wanted)}; the planner knows {PLANNED_MODES}")
    return tuple(m for m in PLANNED_MODES if m in wanted)


@dataclass
class _RouteSearch:
    """Dijkstra over labels (waypoint, tank, hold, bought), cheapest `Cost` first."""
    coords: Mapping[str, tuple[int, int]]
    dest: str
    stations: frozenset[str]
    fuel_capacity: int
    speed: int
    modes: tuple[str, ...]
    unconstrained: bool
    hold: int  # FUEL units the hold can take in all
    arrival_fuel: int
    best: dict[Label, Cost] = field(default_factory=dict)
    parent: dict[Label, tuple[Label, Leave, str]] = field(default_factory=dict)  # (previous label, how it left, mode)
    popped: dict[str, list[tuple[int, int, bool]]] = field(default_factory=dict)
    heap: list = field(default_factory=list)
    tiebreak: Iterator[int] = field(default_factory=itertools.count)

    def __post_init__(self) -> None:
        self.nodes = sorted(self.coords)

    def run(self, start: Label) -> Route | None:
        self.push(start, (0, 0, 0, 0, 0), None)
        while self.heap:
            cost, _, label = heapq.heappop(self.heap)
            if self.best.get(label) != cost:
                continue  # stale entry
            if self.arrived(label):
                return self.route(label)
            if not self.dominated(label):
                self.expand(label, cost)
        return None

    def push(self, label: Label, cost: Cost, via: tuple[Label, Leave, str] | None) -> None:
        self.best[label] = cost
        if via is not None:
            self.parent[label] = via
        heapq.heappush(self.heap, (cost, next(self.tiebreak), label))

    def last_pour(self, here: str, tank: int, cargo: int) -> int:
        """Units moved from the hold into the tank on arrival at the destination: as many as fit whole."""
        return 0 if here in self.stations else min(cargo, (self.fuel_capacity - tank) // FUEL_UNIT)

    def arrived(self, label: Label) -> bool:
        here, tank, cargo, _ = label
        return here == self.dest and tank + self.last_pour(here, tank, cargo) * FUEL_UNIT >= self.arrival_fuel

    def route(self, label: Label) -> Route:
        here, tank, cargo, _ = label
        return _route(self.coords, self.parent, label, self.speed, self.fuel_capacity, self.arrival_fuel,
                      self.last_pour(here, tank, cargo), here in self.stations)

    def dominated(self, label: Label) -> bool:
        """An earlier label here had as much in the tank and the hold, and could buy if this can. Else noted."""
        here, tank, cargo, bought = label
        seen = self.popped.setdefault(here, [])
        if any(t >= tank and c >= cargo and b <= bought for t, c, b in seen):
            return True
        seen.append((tank, cargo, bought))
        return False

    def expand(self, label: Label, cost: Cost) -> None:
        here, tank, cargo, bought = label
        leaving = _departures(here, tank, cargo, bought, self.unconstrained, self.stations, self.fuel_capacity,
                              self.hold)
        for there in self.nodes:
            if there != here:
                dist = distance(self.coords[here], self.coords[there])
                for mode in self.modes:
                    self.relax(label, cost, (there, dist, mode), leaving)

    def relax(self, label: Label, cost: Cost, hop: tuple[str, float, str], leaving: list[Leave]) -> None:
        there, dist, mode = hop
        spend = 0 if self.unconstrained else fuel_cost(dist, mode)
        seconds = travel_seconds(dist, self.speed, mode)
        for leave in leaving:
            nxt = (there, leave[0] - spend, leave[1], leave[2])
            new_cost = _added_cost(cost, mode, seconds, leave)
            if spend <= leave[0] and (nxt not in self.best or new_cost < self.best[nxt]):
                self.push(nxt, new_cost, (label, leave, mode))


def _added_cost(cost: Cost, mode: str, seconds: int, leave: Leave) -> Cost:
    from_cargo = leave[5] > 0
    drift = seconds if mode == "DRIFT" else 0
    return cost[0] + drift, cost[1] + seconds, cost[2] + leave[3] + from_cargo, cost[3] + from_cargo, cost[4] + 1
