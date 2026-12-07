"""
Pure travel math and route planning inside one system. No I/O; used by TravelTo and by the test FakeServer.

Formulas: the navigation formulas published for SpaceTraders v2 by its docs and community guides (the OpenAPI spec
does not state them). `d` is the Euclidean distance between the two waypoints; `round` rounds half up, like the
server's JavaScript `Math.round`:

    fuel    CRUISE / STEALTH: max(1, round(d))   DRIFT: 1   BURN: max(2, 2 * round(d))
    seconds round(round(max(1, d)) * multiplier / speed + 15)
            multiplier: CRUISE 25, DRIFT 250, BURN 12.5, STEALTH 30

A ship with fuel capacity 0 (probes, satellites) spends no fuel. Two waypoints at the same coordinates (a planet
and its moon) are distance 0 apart and still cost 1 fuel. CRUISE (fuel and time) and DRIFT (time) matched live
navigate responses exactly; BURN and STEALTH are unchecked and not planned with.

Planning (`plan_route`) is Dijkstra over states (waypoint, fuel in the tank, FUEL units in the cargo hold, FUEL
bought yet). From a state, the ship may fly to any other waypoint in any allowed flight mode (`modes`: CRUISE, and
DRIFT unless disabled) whose fuel cost fits the fuel it departs with: the fuel it has; a full tank if the waypoint
sells fuel (it refuels there first); or, where fuel is not sold, the fuel it has plus whole FUEL units moved from the
hold. At the first fuel station it stops at, it fills the hold with FUEL (cut afterwards to what the route uses).
Refuelling and buying take no game time. The cost is lexicographic (DRIFT seconds, seconds, refuels, refuels from
cargo, hops):
- DRIFT seconds first, so a CRUISE-only route wins whenever one exists (it has 0), and otherwise the route drifts as
  little as it can (a stranded ship cruises as far as its fuel goes, then drifts the rest to fuel, and cruises on);
- then total flight time; of two equally fast routes the one with fewer refuels, then fewer of them from cargo
  (less FUEL bought), then fewer hops, wins.
Remaining ties are broken deterministically (waypoints are expanded in symbol order, CRUISE before DRIFT), whatever
the order of the input.

A state is accepting when it is at the destination with at least `arrival_fuel` left (the escape reserve, see
`escape_fuel`): the search runs on through states at the destination with less, so the plan may refuel earlier, or
top up, to arrive with the reserve; FUEL left in the hold counts for the reserve as far as it fits whole into the
tank on arrival. A popped state is skipped when the same waypoint was popped before with at least as much fuel in the
tank and in the hold (and FUEL not bought yet if this one has not): that earlier label is no worse in cost and in
resources (and acceptance only asks for more fuel), so it dominates. This keeps the search small while staying exact.
Worst case seen on an 80-waypoint system with a 400 tank and a 40-unit hold: about 2 s of CPU per plan.
"""
import heapq
import itertools
import math
from typing import Iterable, Mapping

from pydantic import BaseModel

FLIGHT_MULTIPLIER = {"CRUISE": 25.0, "DRIFT": 250.0, "BURN": 12.5, "STEALTH": 30.0}


def round_half_up(x: float) -> int:
    return math.floor(x + 0.5)


def distance(a: tuple[int, int], b: tuple[int, int]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def fuel_cost(dist: float, mode: str = "CRUISE", fuel_capacity: int | None = None) -> int:
    """Fuel a hop of `dist` units spends. A ship with `fuel_capacity` 0 spends none."""
    if fuel_capacity == 0:
        return 0
    if mode == "DRIFT":
        return 1
    if mode == "BURN":
        return max(2, 2 * round_half_up(dist))
    return max(1, round_half_up(dist))


def travel_seconds(dist: float, speed: int, mode: str = "CRUISE") -> int:
    """Seconds from departure to arrival for a hop of `dist` units at engine `speed`."""
    return round_half_up(round_half_up(max(1.0, dist)) * FLIGHT_MULTIPLIER[mode] / speed + 15)


PLANNED_MODES = ("CRUISE", "DRIFT")  # flight modes the planner uses; BURN is not planned (see docs/architecture.md)
FUEL_UNIT = 100  # ship fuel per unit of FUEL (market and cargo unit), per the refuel endpoint's description


class Hop(BaseModel):
    """
    Fly to `waypoint` in flight mode `mode`, then, on arrival and in this order: if `refuel`, refuel from the market
    (to a full tank); buy `buy_fuel` units of FUEL into the cargo hold; move `cargo_refuel` units of FUEL from the
    hold into the tank (`FUEL_UNIT` ship fuel each). All three need the ship docked. A hop to where the ship is only
    does the arrival actions (its mode is irrelevant).
    """
    waypoint: str
    refuel: bool = False
    fuel: int = 0  # fuel the flight spends
    seconds: int = 0  # flight time
    mode: str = "CRUISE"
    buy_fuel: int = 0  # FUEL units to buy into cargo (only where fuel is sold)
    cargo_refuel: int = 0  # FUEL units to move from cargo into the tank (only where fuel is not sold)

    @property
    def docks(self) -> bool:
        """Whether the arrival actions need the ship docked."""
        return self.refuel or self.buy_fuel > 0 or self.cargo_refuel > 0


class Route(BaseModel):
    hops: list[Hop]

    @property
    def seconds(self) -> int:
        return sum(h.seconds for h in self.hops)

    @property
    def fuel(self) -> int:
        return sum(h.fuel for h in self.hops)

    @property
    def refuels(self) -> int:
        """Refuels from a market or from cargo."""
        return sum(h.refuel + (h.cargo_refuel > 0) for h in self.hops)

    @property
    def drifts(self) -> int:
        return sum(h.mode == "DRIFT" for h in self.hops)

    @property
    def fuel_bought(self) -> int:
        """FUEL units bought into cargo."""
        return sum(h.buy_fuel for h in self.hops)

    def arrival_fuel(self, fuel: int, fuel_capacity: int) -> int:
        """Fuel in the tank at the end, starting with `fuel` in a tank of `fuel_capacity`."""
        for hop in self.hops:
            fuel = fuel_capacity if hop.refuel else fuel - hop.fuel
            fuel += hop.cargo_refuel * FUEL_UNIT
        return fuel

    def cargo_fuel_left(self, cargo_fuel: int) -> int:
        """FUEL units in the hold at the end, starting with `cargo_fuel`."""
        return cargo_fuel + sum(h.buy_fuel - h.cargo_refuel for h in self.hops)


def escape_fuel(coords: Mapping[str, tuple[int, int]], dest: str, fuel_stations: Iterable[str],
                fuel_capacity: int) -> int:
    """
    The escape reserve at `dest`: the CRUISE fuel of the direct flight from `dest` to its nearest fuel station, so a
    ship that arrives with it can leave in CRUISE. 0 if `dest` sells fuel, if no fuel station is known (there is
    nothing to escape to), or for a ship without a tank. May exceed the tank: then no ship of that tank size can
    leave `dest` in CRUISE.
    """
    stations = [w for w in fuel_stations if w in coords]
    if fuel_capacity <= 0 or dest in stations or not stations:
        return 0
    return min(fuel_cost(distance(coords[dest], coords[w])) for w in stations)


Label = tuple[str, int, int, bool]  # (waypoint, fuel in the tank, FUEL units in the hold, bought FUEL already)
Cost = tuple[int, int, int, int, int]  # (DRIFT seconds, seconds, refuels, refuels from cargo, hops)
# How the ship leaves a waypoint: (tank, hold, bought already, refuelled from the market, bought FUEL here, units
# moved from the hold into the tank).
Leave = tuple[int, int, bool, bool, bool, int]


def plan_route(coords: Mapping[str, tuple[int, int]], start: str, dest: str, fuel: int, fuel_capacity: int,
               speed: int, fuel_stations: Iterable[str] = (), ignore_fuel: bool = False, arrival_fuel: int = 0,
               modes: Iterable[str] = ("CRUISE",), cargo_fuel: int = 0, cargo_room: int = 0) -> Route | None:
    """
    The best route from `start` (with `fuel` in the tank) to `dest` that arrives with at least `arrival_fuel` in the
    tank, or None if there is none. A ship already at `dest` needs no route, whatever it has in the tank.

    `fuel_stations` are the waypoints that sell fuel. `modes` are the flight modes allowed per hop (CRUISE and/or
    DRIFT). A ship with `fuel_capacity` 0 has no fuel constraint, never refuels and only cruises. `ignore_fuel=True`
    plans as if the tank were bottomless (hop fuel costs are still reported; only CRUISE; no arrival reserve): if
    that route happens to fit the fuel on board, it is optimal without knowing where fuel is sold.

    Cargo fuel: `cargo_fuel` FUEL units are in the hold already and `cargo_room` more would fit. At the first fuel
    station the route stops at, the search fills the hold with FUEL; where fuel is not sold it may move whole units
    from the hold into the tank. The purchase is free in the search and then cut to what the route uses
    (`_cut_purchase`), so a route with cargo fuel is never slower than one without. A tank smaller than one FUEL
    unit (`FUEL_UNIT`) does not use cargo fuel.
    """
    wanted = set(modes)
    if not wanted or not wanted <= set(PLANNED_MODES):
        raise ValueError(f"cannot plan with flight modes {sorted(wanted)}; the planner knows {PLANNED_MODES}")
    modes = tuple(m for m in PLANNED_MODES if m in wanted)  # CRUISE first: on equal cost, the CRUISE hop wins
    if start not in coords or dest not in coords:
        return None
    if start == dest:
        return Route(hops=[])
    unconstrained = ignore_fuel or fuel_capacity <= 0
    if unconstrained:
        modes, arrival_fuel = ("CRUISE",), 0  # without a fuel constraint DRIFT is only slower
    if unconstrained or fuel_capacity < FUEL_UNIT:
        cargo_fuel, cargo_room = 0, 0
    hold = cargo_fuel + cargo_room  # FUEL units the hold can take in all
    stations = frozenset(fuel_stations)
    nodes = sorted(coords)
    tiebreak = itertools.count()

    def last_pour(here: str, tank: int, cargo: int) -> int:
        """Units moved from the hold into the tank on arrival at the destination: as many as fit whole."""
        return 0 if here in stations else min(cargo, (fuel_capacity - tank) // FUEL_UNIT)

    start_label: Label = (start, 0 if unconstrained else fuel, cargo_fuel, cargo_room == 0)
    best: dict[Label, Cost] = {start_label: (0, 0, 0, 0, 0)}
    parent: dict[Label, tuple[Label, Leave, str]] = {}  # label -> (previous label, how it left that one, mode)
    popped: dict[str, list[tuple[int, int, bool]]] = {}
    heap = [((0, 0, 0, 0, 0), next(tiebreak), start_label)]
    while heap:
        cost, _, label = heapq.heappop(heap)
        if best.get(label) != cost:
            continue  # stale entry
        here, tank, cargo, bought = label
        if here == dest and tank + last_pour(here, tank, cargo) * FUEL_UNIT >= arrival_fuel:
            return _route(coords, parent, label, speed, fuel_capacity, arrival_fuel, last_pour(here, tank, cargo),
                          here in stations)
        if any(t >= tank and c >= cargo and b <= bought for t, c, b in popped.get(here, ())):
            continue  # dominated: an earlier label had as much in the tank and the hold, and could buy if this can
        popped.setdefault(here, []).append((tank, cargo, bought))
        leaving = _departures(here, tank, cargo, bought, unconstrained, stations, fuel_capacity, hold)
        for there in nodes:
            if there == here:
                continue
            dist = distance(coords[here], coords[there])
            for mode in modes:
                spend = 0 if unconstrained else fuel_cost(dist, mode)
                seconds = travel_seconds(dist, speed, mode)
                drift = seconds if mode == "DRIFT" else 0
                for leave in leaving:
                    departing_with, cargo_left, bought_now, refuel, _, poured = leave
                    if spend > departing_with:
                        continue
                    nxt = (there, departing_with - spend, cargo_left, bought_now)
                    from_cargo = poured > 0
                    new_cost = (cost[0] + drift, cost[1] + seconds, cost[2] + refuel + from_cargo,
                                cost[3] + from_cargo, cost[4] + 1)
                    if nxt not in best or new_cost < best[nxt]:
                        best[nxt] = new_cost
                        parent[nxt] = (label, leave, mode)
                        heapq.heappush(heap, (new_cost, next(tiebreak), nxt))
    return None


def _departures(here: str, tank: int, cargo: int, bought: bool, unconstrained: bool, stations: frozenset[str],
                fuel_capacity: int, hold: int) -> list[Leave]:
    """
    Each way to leave `here`: with what is on board; where fuel is sold, with a full tank, and at the first such
    station with a full hold of FUEL (not optional there: it only adds fuel, and is cut to what the route uses
    afterwards); where fuel is not sold, after moving 1, 2, ... whole units from the hold into the tank.
    """
    if unconstrained:
        return [(tank, cargo, bought, False, False, 0)]
    if here in stations:
        buys = not bought
        cargo = hold if buys else cargo
        leaving = [(tank, cargo, True, False, buys, 0)]
        if tank < fuel_capacity:
            leaving.append((fuel_capacity, cargo, True, True, buys, 0))
        return leaving
    leaving = [(tank, cargo, bought, False, False, 0)]
    for units in range(1, min(cargo, (fuel_capacity - tank) // FUEL_UNIT) + 1):
        leaving.append((tank + units * FUEL_UNIT, cargo - units, bought, False, False, units))
    return leaving


def _route(coords: Mapping[str, tuple[int, int]], parent: dict, label: Label, speed: int, fuel_capacity: int,
           arrival_fuel: int, last_pour: int, dest_sells_fuel: bool) -> Route:
    """
    Rebuild the hops ending at `label`. What the ship does before leaving waypoint w (refuel, buy, pour) it does on
    arrival there, so it goes on the hop to w (or on a hop to the start, for the start).
    """
    edges: list[tuple[Label, Label, Leave, str]] = []  # (from, to, how it left `from`, mode)
    while label in parent:
        prev, leave, mode = parent[label]
        edges.append((prev, label, leave, mode))
        label = prev
    edges.reverse()
    # At each edge's origin: [refuel from the market, FUEL units bought, units moved from the hold into the tank].
    actions = [[leave[3], 0, leave[5]] for _, _, leave, _ in edges]
    last_pour = _cut_purchase(edges, actions, last_pour, arrival_fuel, 0 if dest_sells_fuel else fuel_capacity)
    hops: list[Hop] = []
    refuel, buy, pour = actions[0]
    if refuel or buy or pour:
        hops.append(Hop(waypoint=edges[0][0][0], refuel=refuel, buy_fuel=buy, cargo_refuel=pour))
    for i, (frm, to, _, mode) in enumerate(edges):
        dist = distance(coords[frm[0]], coords[to[0]])
        refuel, buy, pour = actions[i + 1] if i + 1 < len(edges) else (False, 0, last_pour)
        hops.append(Hop(waypoint=to[0], refuel=refuel, fuel=fuel_cost(dist, mode, fuel_capacity),
                        seconds=travel_seconds(dist, speed, mode), mode=mode, buy_fuel=buy, cargo_refuel=pour))
    return Route(hops=hops)


def _cut_purchase(edges: list, actions: list[list], last_pour: int, arrival_fuel: int, top_up_to: int) -> int:
    """
    Set the FUEL purchase (the search bought a full hold) to what the route uses, in `actions`, and return the units
    to move into the tank on arrival.

    The route uses bought fuel if, after buying, it moves cargo fuel into the tank on the way, or needs cargo fuel
    on arrival to keep the reserve. Then it buys what those take plus enough to top the tank up on arrival, less
    what the hold had already, within the room in the hold. Only whole units move into the tank, so the tank ends
    less than one unit (`FUEL_UNIT`) short of full and the hold empty of the fuel it bought. Otherwise it buys
    nothing. FUEL the hold had before is moved into the tank on arrival as far as it fits whole. `top_up_to` is the
    tank's capacity, or 0 at a destination that sells fuel (no top-up from the hold there).
    """
    buy_at = next((i for i, (_, _, leave, _) in enumerate(edges) if leave[4]), None)
    if buy_at is None:
        return last_pour
    final_tank = edges[-1][1][1]
    before, full = edges[buy_at][0][2], edges[buy_at][1][2]  # units in the hold on arrival there, after buying
    moved_after = sum(a[2] for a in actions[buy_at + 1:])
    top_up = max(0, top_up_to - final_tank) // FUEL_UNIT
    if moved_after > 0 or final_tank < arrival_fuel:
        actions[buy_at][1] = min(full, moved_after + top_up) - before if moved_after + top_up > before else 0
    return min(before + actions[buy_at][1] - moved_after, top_up)
