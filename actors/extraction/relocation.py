"""How far a ship is from a site: the flight from the site's nearest fuel station, and the one trip to get out there.

A flight cap is measured from the fuel station, where the ship will work from; getting there the first time (a ship
parked at a shipyard may be hours away) is a relocation with its own, larger cap."""
from typing import Any, Mapping

from actors.extraction.access import Craft, craft_of, flight_seconds, fuel_stations, site_access
from actors.routing import distance
from actors.trade import cached_coords

DEFAULT_WITHIN = 3600  # s: the flight from the fuel station nearest the site
DEFAULT_RELOCATION = 8100  # s (about 2 h): the one-time flight to get there from where the ship is
CLOSE_BAND = 600  # s: sites whose fuel stations are within the same band are equally close


def station_seconds(coords: Mapping[str, tuple[int, int]], stations: list[str], site: str,
                    craft: Craft) -> int | None:
    """Seconds from the site's nearest fuel station to it (`site_access`); None: `craft` cannot get there and away."""
    access = site_access(coords, stations, site, craft)
    if access.how is None:
        return None
    return 0 if access.seconds is None and craft.fuel <= 0 else access.seconds


def approach_station(coords: Mapping[str, tuple[int, int]], stations: list[str], site: str) -> str | None:
    """The fuel station nearest `site`; None if unknown."""
    if site not in coords:
        return None
    return min((w for w in stations if w in coords), key=lambda w: (distance(coords[w], coords[site]), w),
               default=None)


def approach_seconds(reader: Any, system: str, ship: Any, site: str) -> int | None:
    """The flight of the models Ship `ship`, from where it is, to `site` or to the fuel station nearest it, whichever
    is shorter; None: neither can be planned."""
    coords, stations = cached_coords(reader, system), fuel_stations(reader, system)
    if site not in coords:
        return None
    station = approach_station(coords, stations, site)
    start, craft = ship.nav.route.destination.symbol, craft_of(ship, True)
    found = [flight_seconds(coords, stations, start, w, craft, ship.fuel.current) for w in (site, station) if w]
    return min((s for s in found if s is not None), default=None)


def near(reader: Any, system: str, ship: str | None, waypoints: list[str], within: float,
         relocation: float = DEFAULT_RELOCATION) -> list[str]:
    """The `waypoints` in range of the cached `ship`: at most `within` seconds from their fuel station, and at most
    max(`within`, `relocation`) from where the ship is to get there. All of them if the ship is unknown."""
    cached = reader.ship(ship) if ship and hasattr(reader, "ship") else None
    if cached is None:
        return list(waypoints)
    coords, stations = cached_coords(reader, system), fuel_stations(reader, system)
    craft = craft_of(cached.value, True)

    def in_range(site: str) -> bool:
        from_station = station_seconds(coords, stations, site, craft)
        if from_station is None or from_station > within:
            return False
        approach = approach_seconds(reader, system, cached.value, site)
        return approach is not None and approach <= max(within, relocation)

    return [w for w in waypoints if in_range(w)]


def closeness(seconds: int | None) -> float:
    """The band of a flight from a fuel station, the closest first (unknown last)."""
    return float("inf") if seconds is None else seconds // CLOSE_BAND
