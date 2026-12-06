"""
Pure travel math and route planning inside one system. No I/O; used by TravelTo and by the test FakeServer.

Formulas: the navigation formulas published for SpaceTraders v2 by its docs and community guides (the OpenAPI spec
does not state them). `d` is the Euclidean distance between the two waypoints; `round` rounds half up, like the
server's JavaScript `Math.round`:

    fuel    CRUISE / STEALTH: max(1, round(d))   DRIFT: 1   BURN: max(2, 2 * round(d))
    seconds round(round(max(1, d)) * multiplier / speed + 15)
            multiplier: CRUISE 25, DRIFT 250, BURN 12.5, STEALTH 30

A ship with fuel capacity 0 (probes, satellites) spends no fuel. Two waypoints at the same coordinates (a planet
and its moon) are distance 0 apart and still cost 1 fuel. Not yet checked against live navigate responses (fuel
`consumed`, `departureTime`/`arrival`): do so before trusting arrival estimates to the second.

Planning (`plan_route`) is Dijkstra over states (waypoint, fuel left). From a state, the ship may fly to any other
waypoint whose fuel cost fits the fuel it departs with: the fuel it has, or a full tank if the waypoint sells fuel
(it refuels there first). Refuelling takes no game time; the cost is lexicographic (seconds, refuels, hops), so of
two equally fast routes the one with fewer refuels, then fewer hops, wins. Remaining ties are broken
deterministically (waypoints are expanded in symbol order), whatever the order of the input. A popped state is
skipped when the same waypoint was popped before with at least as much fuel: that earlier label is no worse in cost
and in fuel, so it dominates. This keeps the search small while staying exact.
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


class Hop(BaseModel):
    """Fly to `waypoint`; if `refuel`, dock and refuel there on arrival. A hop to where the ship is only refuels."""
    waypoint: str
    refuel: bool = False
    fuel: int = 0  # fuel the flight spends
    seconds: int = 0  # flight time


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


def plan_route(coords: Mapping[str, tuple[int, int]], start: str, dest: str, fuel: int, fuel_capacity: int,
               speed: int, fuel_stations: Iterable[str] = (), ignore_fuel: bool = False) -> Route | None:
    """
    The fastest route from `start` (with `fuel` in the tank) to `dest`, or None if there is none.

    `fuel_stations` are the waypoints that sell fuel. A ship with `fuel_capacity` 0 has no fuel constraint and never
    refuels. `ignore_fuel=True` plans as if the tank were bottomless (hop fuel costs are still reported): if that
    route happens to fit the fuel on board, it is optimal without knowing where fuel is sold.
    """
    if start not in coords or dest not in coords:
        return None
    if start == dest:
        return Route(hops=[])
    unconstrained = ignore_fuel or fuel_capacity <= 0
    stations = frozenset(fuel_stations)
    nodes = sorted(coords)
    tiebreak = itertools.count()

    start_label = (start, 0 if unconstrained else fuel)
    best: dict[tuple[str, int], tuple[int, int, int]] = {start_label: (0, 0, 0)}
    parent: dict[tuple[str, int], tuple[tuple[str, int], bool]] = {}
    most_fuel_popped: dict[str, int] = {}
    heap = [((0, 0, 0), next(tiebreak), start_label)]
    while heap:
        cost, _, label = heapq.heappop(heap)
        if best.get(label) != cost:
            continue  # stale entry
        here, tank = label
        if here == dest:
            return _route(coords, parent, label, speed, fuel_capacity)
        if most_fuel_popped.get(here, -1) >= tank:
            continue  # dominated by an earlier label with as much fuel or more
        most_fuel_popped[here] = tank
        departures = [(tank, False)]
        if not unconstrained and here in stations and tank < fuel_capacity:
            departures.append((fuel_capacity, True))
        for there in nodes:
            if there == here:
                continue
            dist = distance(coords[here], coords[there])
            spend = 0 if unconstrained else fuel_cost(dist)
            seconds = travel_seconds(dist, speed)
            for departing_with, refuel in departures:
                if spend > departing_with:
                    continue
                nxt = (there, departing_with - spend)
                new_cost = (cost[0] + seconds, cost[1] + refuel, cost[2] + 1)
                if nxt not in best or new_cost < best[nxt]:
                    best[nxt] = new_cost
                    parent[nxt] = (label, refuel)
                    heapq.heappush(heap, (new_cost, next(tiebreak), nxt))
    return None


def _route(coords: Mapping[str, tuple[int, int]], parent: dict, label: tuple[str, int], speed: int,
           fuel_capacity: int) -> Route:
    """Rebuild the hops ending at `label`. A refuel before leaving waypoint w is a `refuel` flag on the hop to w."""
    edges: list[tuple[str, str, bool]] = []  # (from, to, refuelled before leaving `from`)
    while label in parent:
        prev, refuel = parent[label]
        edges.append((prev[0], label[0], refuel))
        label = prev
    edges.reverse()
    hops: list[Hop] = []
    if edges[0][2]:
        hops.append(Hop(waypoint=edges[0][0], refuel=True))  # refuel where the ship already is
    for i, (frm, to, _) in enumerate(edges):
        dist = distance(coords[frm], coords[to])
        refuel_here = i + 1 < len(edges) and edges[i + 1][2]
        hops.append(Hop(waypoint=to, refuel=refuel_here, fuel=fuel_cost(dist, fuel_capacity=fuel_capacity),
                        seconds=travel_seconds(dist, speed)))
    return Route(hops=hops)
