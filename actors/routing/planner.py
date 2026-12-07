"""plan_route: the Dijkstra planner over waypoints, flight modes and fuel."""
import heapq
import itertools
from typing import Iterable, Mapping

from actors.routing.formulas import FUEL_UNIT, PLANNED_MODES, distance, fuel_cost, travel_seconds
from actors.routing.route import Route
from actors.routing.search import Cost, Label, Leave, _departures, _route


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
