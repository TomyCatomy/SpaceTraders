"""The escape reserve of a destination farther from fuel than the tank holds: FUEL units kept in the hold."""
from typing import Iterable, Mapping

from actors.routing.formulas import FUEL_UNIT, distance
from actors.routing.planner import plan_route

ESCAPE_STATIONS = 3  # the nearest fuel stations an escape route is planned to
DRIFT_RESERVE = 1  # fuel to arrive with to leave again in DRIFT (one hop to a fuel station costs 1)


def topped_up(fuel_capacity: int) -> int:
    """The least fuel a tank holds after a top-up from the hold: full for a tank under one FUEL unit (one unit fills
    it), else within one unit of full (only whole units fit)."""
    return fuel_capacity if fuel_capacity < FUEL_UNIT else fuel_capacity - FUEL_UNIT + 1


def escape_cargo(coords: Mapping[str, tuple[int, int]], dest: str, fuel_stations: Iterable[str], fuel_capacity: int,
                 speed: int, hold: int) -> int | None:
    """
    The FUEL units to keep in the hold at `dest`, with the tank topped up (`topped_up`), to cruise from there to one
    of the ESCAPE_STATIONS nearest fuel stations, refuelling from the hold on the way: the fewest the planner's
    least-fuel CRUISE route (time value 0) takes with up to `hold` units aboard. None if no route with `hold` units
    gets there (or `dest` is not a waypoint), 0 if the tank alone does.
    """
    stations = sorted((w for w in fuel_stations if w in coords and dest in coords),
                      key=lambda w: (distance(coords[dest], coords[w]), w))
    best = None
    for station in stations[:ESCAPE_STATIONS]:
        route = plan_route(coords, dest, station, topped_up(fuel_capacity), fuel_capacity, speed, stations,
                           cargo_fuel=hold, time_value=0, fuel_price=1)
        if route is not None:
            used = sum(h.cargo_refuel for h in route.hops)
            best = used if best is None else min(best, used)
    return best
