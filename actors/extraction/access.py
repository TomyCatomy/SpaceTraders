"""How each ship reaches a site and leaves it again (pure): CRUISE, with FUEL kept in the hold, or DRIFT.

Planning the routes is slow and the startup script asks for every site and ship each tick, on the event loop every
actor shares, so answers are remembered by what they depend on."""
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Mapping

from pydantic import BaseModel

from actors.routing import distance, plan_route
from actors.travel import TravelState, escapes

FUEL_LISTINGS = ("EXPORT", "EXCHANGE")  # where FUEL is sold


@dataclass(frozen=True)
class Craft:
    """A ship as the ranking sees it."""
    name: str
    speed: int
    fuel: int  # tank
    hold: int  # cargo capacity
    drift: bool = False  # a one-way DRIFT trip counts as reaching a site (a surveyor or extractor parked there)


class SiteAccess(BaseModel):
    """`how`: CRUISE (the tank keeps the escape reserve), CARGO_FUEL (`fuel_units` FUEL kept in the hold to cruise
    out), DRIFT (one way, keeping the fuel to drift out); None: out of reach. Seconds from and back to the nearest
    fuel station, as TravelTo would plan them with a full tank and an empty hold. `reachable`: CRUISE or
    CARGO_FUEL, or DRIFT for a craft that may drift."""
    ship: str
    how: str | None
    reachable: bool = True
    fuel_units: int = 0
    seconds: int | None = None
    leave_seconds: int | None = None


def craft_of(ship: Any, drift: bool = False) -> Craft:
    """A Craft from a models Ship."""
    return Craft(ship.symbol, ship.engine.speed, ship.fuel.capacity, ship.cargo.capacity, drift)


def fuel_stations(reader: Any, system: str) -> list[str]:
    return sorted({m for listing in FUEL_LISTINGS for m in reader.markets_trading("FUEL", system=system,
                                                                                   listing=listing)})


def site_access(coords: Mapping[str, tuple[int, int]], stations: list[str], site: str, craft: Craft) -> SiteAccess:
    """How `craft` gets from its nearest fuel station to `site` and away again (`escapes`: the ways TravelTo
    keeps, best first, with `drift_escape`)."""
    return _access(tuple(coords.items()), tuple(stations), site, craft)


@lru_cache(maxsize=50_000)
def _access(points: tuple, stations: tuple[str, ...], site: str, craft: Craft) -> SiteAccess:
    coords = dict(points)
    known = [w for w in stations if w in coords]
    if site not in coords or not known or site in known or craft.fuel <= 0:
        return SiteAccess(ship=craft.name, how="CRUISE", seconds=0 if site in known else None)
    start = min(known, key=lambda w: (distance(coords[w], coords[site]), w))
    for how, fuel, units in escapes(_trip(coords, known, site, craft)):
        access = _planned(coords, known, (start, site), craft, (how, fuel, units))
        if access is not None:
            return access
    return SiteAccess(ship=craft.name, how=None, reachable=False)


def _trip(coords: Mapping[str, tuple[int, int]], stations: list[str], site: str, craft: Craft) -> TravelState:
    """The trip to `site` as `escapes` judges it: a full tank, an empty hold."""
    return TravelState(ship=craft.name, dest=site, drift_escape=True, coords=dict(coords), fuel_stations=stations,
                       fuel=craft.fuel, fuel_capacity=craft.fuel, speed=craft.speed, cargo_room=craft.hold)


def flight_seconds(coords: Mapping[str, tuple[int, int]], stations: list[str], start: str, site: str, craft: Craft,
                   fuel: int) -> int | None:
    """Seconds from `start`, with `fuel` in the tank, to `site` as TravelTo would plan them (refuelling on the way,
    DRIFT where it must, keeping the best escape that routes); None if unknown or out of reach."""
    return _flight(tuple(coords.items()), tuple(stations), start, site, craft, fuel)


@lru_cache(maxsize=50_000)
def _flight(points: tuple, stations: tuple[str, ...], start: str, site: str, craft: Craft, fuel: int) -> int | None:
    coords = dict(points)
    known = [w for w in stations if w in coords]
    if site not in coords or not known:
        return None
    for _, arrival, units in escapes(_trip(coords, known, site, craft)):
        route = plan_route(coords, start, site, fuel, craft.fuel, craft.speed, known, arrival_fuel=arrival,
                           arrival_cargo=units, modes=("CRUISE", "DRIFT"), cargo_room=craft.hold)
        if route is not None:
            return route.seconds
    return None


def _planned(coords: Mapping[str, tuple[int, int]], stations: list[str], ends: tuple[str, str], craft: Craft,
             escape: tuple[str, int, int]) -> SiteAccess | None:
    """The trip there keeping `escape` (how, tank, FUEL units), and the trip back with what it kept; None if none."""
    (start, site), (how, fuel, units) = ends, escape
    modes = ("CRUISE", "DRIFT") if how == "DRIFT" else ("CRUISE",)
    there = plan_route(coords, start, site, craft.fuel, craft.fuel, craft.speed, stations, arrival_fuel=fuel,
                       arrival_cargo=units, modes=modes, cargo_room=craft.hold)
    if there is None:
        return None
    back = plan_route(coords, site, start, there.arrival_fuel(craft.fuel, craft.fuel), craft.fuel, craft.speed,
                      stations, modes=modes, cargo_fuel=units)
    return SiteAccess(ship=craft.name, how=how, reachable=how != "DRIFT" or craft.drift, fuel_units=units,
                      seconds=there.seconds, leave_seconds=None if back is None else back.seconds)
