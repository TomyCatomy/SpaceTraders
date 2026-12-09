"""plan_route: the Dijkstra planner over waypoints, flight modes and fuel."""
import heapq
import itertools
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Mapping

from actors.routing.cost import DEFAULT_FUEL_PRICE, ZERO, Cost, CostModel
from actors.routing.formulas import distance, fuel_cost, pour_units, poured, travel_seconds
from actors.routing.route import Route
from actors.routing.search import Label, Leave, _checked_modes, _departures, _route, _unconstrained_modes


def plan_route(coords: Mapping[str, tuple[int, int]], start: str, dest: str, fuel: int, fuel_capacity: int,
               speed: int, fuel_stations: Iterable[str] = (), ignore_fuel: bool = False, arrival_fuel: int = 0,
               modes: Iterable[str] = ("CRUISE",), cargo_fuel: int = 0, cargo_room: int = 0,
               time_value: float | None = None, fuel_price: float | None = None,
               arrival_cargo: int = 0) -> Route | None:
    """
    The best route from `start` (with `fuel` in the tank) to `dest` that arrives with at least `arrival_fuel` in the
    tank (after topping it up from the hold) and `arrival_cargo` FUEL units left in the hold, or None if there is
    none. A ship already at `dest` needs no route, whatever it has aboard.

    `fuel_stations` are the waypoints that sell fuel. `modes` are the flight modes allowed per hop (any of
    PLANNED_MODES: CRUISE, BURN, DRIFT). A ship with `fuel_capacity` 0 has no fuel constraint, never refuels and only
    cruises (whether such a ship may BURN is not known). `ignore_fuel=True` plans as if the tank were bottomless (hop
    fuel costs are still reported; CRUISE, and BURN if allowed, never DRIFT; no arrival reserve): if that route
    happens to fit the fuel on board, it is optimal without knowing where fuel is sold.

    Cargo fuel: `cargo_fuel` FUEL units are in the hold already and `cargo_room` more would fit. At the first fuel
    station the route stops at, the search fills the hold with FUEL; where fuel is not sold it may move whole units
    from the hold into the tank (`pour_units`: a tank smaller than one unit, `FUEL_UNIT`, takes one unit and is
    filled, the rest of the unit lost). The purchase is free in the search and then cut to what the route uses
    (`_cut_purchase`), so a route with cargo fuel is never slower than one without. `arrival_cargo` units kept in
    the hold are the escape reserve of a destination farther from fuel than the tank holds (`escape_cargo`).

    Cost: `time_value` None ranks by flight time; a `time_value` (credits per second) ranks by credits, the flight
    time at that value plus the fuel burned at `fuel_price` (credits per FUEL unit; default DEFAULT_FUEL_PRICE), so
    BURN is taken only where the time it saves is worth its extra fuel (`CostModel`). Either way DRIFT stays a last
    resort, and refuels, refuels from cargo and hops break ties.
    """
    modes = _checked_modes(modes)
    if start not in coords or dest not in coords:
        return None
    if start == dest:
        return Route(hops=[])
    unconstrained = ignore_fuel or fuel_capacity <= 0
    if unconstrained:
        modes, arrival_fuel = _unconstrained_modes(modes, fuel_capacity), 0
    if unconstrained:
        cargo_fuel, cargo_room, arrival_cargo = 0, 0, 0
    pricing = CostModel(time_value, DEFAULT_FUEL_PRICE if fuel_price is None else fuel_price)
    search = _RouteSearch(coords, dest, frozenset(fuel_stations), fuel_capacity, speed, modes, unconstrained,
                          cargo_fuel + cargo_room, (arrival_fuel, arrival_cargo), pricing)
    return search.run((start, 0 if unconstrained else fuel, cargo_fuel, cargo_room == 0))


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
    arrival: tuple[int, int]  # (fuel in the tank after the top-up, FUEL units left in the hold)
    pricing: CostModel
    best: dict[Label, Cost] = field(default_factory=dict)
    parent: dict[Label, tuple[Label, Leave, str]] = field(default_factory=dict)  # (previous label, how it left, mode)
    popped: dict[str, list[tuple[int, int, bool]]] = field(default_factory=dict)
    heap: list = field(default_factory=list)
    tiebreak: Iterator[int] = field(default_factory=itertools.count)

    def __post_init__(self) -> None:
        self.nodes = sorted(self.coords)

    def run(self, start: Label) -> Route | None:
        self.push(start, ZERO, None)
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
        """Units moved from the hold into the tank on arrival at the destination: as many as fit (`pour_units`),
        of those not kept for leaving."""
        spare = cargo - self.arrival[1]
        return 0 if here in self.stations else max(0, min(spare, pour_units(tank, self.fuel_capacity)))

    def arrived(self, label: Label) -> bool:
        here, tank, cargo, _ = label
        if here != self.dest or cargo < self.arrival[1]:
            return False
        return poured(tank, self.last_pour(here, tank, cargo), self.fuel_capacity) >= self.arrival[0]

    def route(self, label: Label) -> Route:
        here, tank, cargo, _ = label
        return _route(self.coords, self.parent, label, self.speed, self.fuel_capacity, self.arrival,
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
        burned = fuel_cost(dist, mode, self.fuel_capacity)
        spend = 0 if self.unconstrained else burned
        seconds = travel_seconds(dist, self.speed, mode)
        for leave in leaving:
            nxt = (there, leave[0] - spend, leave[1], leave[2])
            new_cost = self.pricing.added(cost, mode, seconds, burned, leave[3], leave[5] > 0)
            if spend <= leave[0] and (nxt not in self.best or new_cost < self.best[nxt]):
                self.push(nxt, new_cost, (label, leave, mode))

