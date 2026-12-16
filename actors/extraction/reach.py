"""Far sites for ships added or moved while running: reachable at all, and whether the site needs `drift`."""
from typing import Any

from actors.extraction.access import Craft, fuel_stations, site_access
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError
from actors.trade import cached_coords

DEFAULT_SPEED = 10  # a ship the cache has not seen: only the seconds of its trip depend on it


class SiteUnreachable(AllocationError):
    """A ship cannot get to the site and leave it again, even drifting."""
    code = "site_unreachable"
    fix: list = []  # no ready-made request: use another waypoint (`extraction_sites` lists the reachable ones)


def site_drift(reader: Any, system: str, waypoint: str, ships: list[ShipInfo], drift: bool | None) -> bool:
    """Whether the site's trips need `drift` (the ships' tanks cannot keep a CRUISE escape from the nearest FUEL
    seller; `access.py`): None takes what `site_access` finds, True forces it, False refuses a site that needs it.
    AllocationError if a ship cannot get there and away at all. Without a cache (nothing known) it is `drift`.
    Speed (only the trip's seconds) comes from the cached ship, else DEFAULT_SPEED."""
    if reader is None or not hasattr(reader, "markets_trading") or not ships:
        return bool(drift)
    coords, stations, needed = cached_coords(reader, system), fuel_stations(reader, system), []
    for ship in ships:
        access = site_access(coords, stations, waypoint, _craft(reader, ship))
        if access.how is None:
            raise SiteUnreachable(f"{ship.symbol} cannot reach {waypoint} and leave it again (even drifting); "
                                  "pick a site nearer a FUEL market")
        if access.how == "DRIFT":
            needed.append(ship.symbol)
    if needed and drift is False:
        raise AllocationError(f"{needed} reach {waypoint} only by drifting, but drift is off")
    return bool(needed) or bool(drift)


def _craft(reader: Any, ship: ShipInfo) -> Craft:
    cached = reader.ship(ship.symbol) if hasattr(reader, "ship") else None
    speed = cached.value.engine.speed if cached is not None else DEFAULT_SPEED
    return Craft(ship.symbol, speed, ship.fuel_capacity, ship.cargo_capacity, True)
