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

Planning (`plan_route`) is Dijkstra over states (waypoint, fuel left). From a state, the ship may fly to any other
waypoint in any allowed flight mode (`modes`: CRUISE, and DRIFT unless disabled) whose fuel cost fits the fuel it
departs with: the fuel it has, or a full tank if the waypoint sells fuel (it refuels there first). Refuelling takes no
game time. The cost is lexicographic (DRIFT seconds, seconds, refuels, hops):
- DRIFT seconds first, so a CRUISE-only route wins whenever one exists (it has 0), and otherwise the route drifts as
  little as it can (a stranded ship cruises as far as its fuel goes, then drifts the rest to fuel, and cruises on);
- then total flight time; of two equally fast routes the one with fewer refuels, then fewer hops, wins.
Remaining ties are broken deterministically (waypoints are expanded in symbol order, CRUISE before DRIFT), whatever
the order of the input.

A state is accepting when it is at the destination with at least `arrival_fuel` left (the escape reserve, see
`escape_fuel`): the search runs on through states at the destination with less, so the plan may refuel earlier, or
top up, to arrive with the reserve. A popped state is skipped when the same waypoint was popped before with at least
as much fuel: that earlier label is no worse in cost and in fuel (and acceptance only asks for more fuel), so it
dominates. This keeps the search small while staying exact.

The label is a tuple and the ways to leave a waypoint come from `_departures`, so another resource (fuel carried as
cargo) can be added to the label and its departures without changing the search.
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


class Hop(BaseModel):
    """
    Fly to `waypoint` in flight mode `mode`; if `refuel`, dock and refuel there on arrival. A hop to where the ship
    is only refuels (its mode is irrelevant).
    """
    waypoint: str
    refuel: bool = False
    fuel: int = 0  # fuel the flight spends
    seconds: int = 0  # flight time
    mode: str = "CRUISE"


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
        return sum(h.refuel for h in self.hops)

    @property
    def drifts(self) -> int:
        return sum(h.mode == "DRIFT" for h in self.hops)

    def arrival_fuel(self, fuel: int, fuel_capacity: int) -> int:
        """Fuel left at the end, starting with `fuel` in a tank of `fuel_capacity`."""
        for hop in self.hops:
            fuel = fuel_capacity if hop.refuel else fuel - hop.fuel
        return fuel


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


Label = tuple[str, int]  # (waypoint, fuel in the tank)
Cost = tuple[int, int, int, int]  # (DRIFT seconds, seconds, refuels, hops)


def plan_route(coords: Mapping[str, tuple[int, int]], start: str, dest: str, fuel: int, fuel_capacity: int,
               speed: int, fuel_stations: Iterable[str] = (), ignore_fuel: bool = False, arrival_fuel: int = 0,
               modes: Iterable[str] = ("CRUISE",)) -> Route | None:
    """
    The best route from `start` (with `fuel` in the tank) to `dest` that arrives with at least `arrival_fuel` left,
    or None if there is none. A ship already at `dest` needs no route, whatever it has in the tank.

    `fuel_stations` are the waypoints that sell fuel. `modes` are the flight modes allowed per hop (CRUISE and/or
    DRIFT). A ship with `fuel_capacity` 0 has no fuel constraint, never refuels and only cruises. `ignore_fuel=True`
    plans as if the tank were bottomless (hop fuel costs are still reported; only CRUISE; no arrival reserve): if
    that route happens to fit the fuel on board, it is optimal without knowing where fuel is sold.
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
    stations = frozenset(fuel_stations)
    nodes = sorted(coords)
    tiebreak = itertools.count()

    start_label: Label = (start, 0 if unconstrained else fuel)
    best: dict[Label, Cost] = {start_label: (0, 0, 0, 0)}
    parent: dict[Label, tuple[Label, bool, str]] = {}  # label -> (previous label, refuelled before leaving it, mode)
    most_fuel_popped: dict[str, int] = {}
    heap = [((0, 0, 0, 0), next(tiebreak), start_label)]
    while heap:
        cost, _, label = heapq.heappop(heap)
        if best.get(label) != cost:
            continue  # stale entry
        here, tank = label
        if here == dest and tank >= arrival_fuel:
            return _route(coords, parent, label, speed, fuel_capacity)
        if most_fuel_popped.get(here, -1) >= tank:
            continue  # dominated by an earlier label with as much fuel or more
        most_fuel_popped[here] = tank
        leaving = _departures(here, tank, unconstrained, stations, fuel_capacity)
        for there in nodes:
            if there == here:
                continue
            dist = distance(coords[here], coords[there])
            for mode in modes:
                spend = 0 if unconstrained else fuel_cost(dist, mode)
                seconds = travel_seconds(dist, speed, mode)
                drift = seconds if mode == "DRIFT" else 0
                for departing_with, refuel in leaving:
                    if spend > departing_with:
                        continue
                    nxt = (there, departing_with - spend)
                    new_cost = (cost[0] + drift, cost[1] + seconds, cost[2] + refuel, cost[3] + 1)
                    if nxt not in best or new_cost < best[nxt]:
                        best[nxt] = new_cost
                        parent[nxt] = (label, refuel, mode)
                        heapq.heappush(heap, (new_cost, next(tiebreak), nxt))
    return None


def _departures(here: str, tank: int, unconstrained: bool, stations: frozenset[str],
                fuel_capacity: int) -> list[tuple[int, bool]]:
    """
    (fuel departing with, refuelled first) for each way to leave `here`: with what is in the tank, or (where fuel is
    sold and the tank is not full) with a full tank.
    """
    leaving = [(tank, False)]
    if not unconstrained and here in stations and tank < fuel_capacity:
        leaving.append((fuel_capacity, True))
    return leaving


def _route(coords: Mapping[str, tuple[int, int]], parent: dict, label: Label, speed: int,
           fuel_capacity: int) -> Route:
    """Rebuild the hops ending at `label`. A refuel before leaving waypoint w is a `refuel` flag on the hop to w."""
    edges: list[tuple[str, str, bool, str]] = []  # (from, to, refuelled before leaving `from`, mode)
    while label in parent:
        prev, refuel, mode = parent[label]
        edges.append((prev[0], label[0], refuel, mode))
        label = prev
    edges.reverse()
    hops: list[Hop] = []
    if edges[0][2]:
        hops.append(Hop(waypoint=edges[0][0], refuel=True))  # refuel where the ship already is
    for i, (frm, to, _, mode) in enumerate(edges):
        dist = distance(coords[frm], coords[to])
        refuel_here = i + 1 < len(edges) and edges[i + 1][2]
        hops.append(Hop(waypoint=to, refuel=refuel_here, fuel=fuel_cost(dist, mode, fuel_capacity),
                        seconds=travel_seconds(dist, speed, mode), mode=mode))
    return Route(hops=hops)
