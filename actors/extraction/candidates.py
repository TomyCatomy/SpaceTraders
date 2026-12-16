"""Which asteroids to survey before choosing a mining site (pure over a CacheReader)."""
from datetime import datetime
from typing import Any

from actors.extraction.access import craft_of, fuel_stations, site_access
from actors.routing import distance
from actors.survey import SURVEYABLE_TYPES
from actors.trade import cached_coords

DEFAULT_MAX_DISTANCE = 500  # an asteroid farther than this from every market is not worth hauling from


def _has_trait(w: Any, trait: str) -> bool:
    return any(t.symbol == trait for t in w.traits or [])


def survey_candidates(reader: Any, system: str, now: datetime, start: str | None = None,
                      max_distance: float = DEFAULT_MAX_DISTANCE, per_site: int = 1) -> list[str]:
    """The cached asteroids of `system` within `max_distance` of a market, not STRIPPED, with fewer than `per_site`
    valid surveys, in a nearest-neighbour tour from `start`."""
    cached = reader.waypoints(system)
    waypoints = cached.value if cached else []
    markets = [(w.x, w.y) for w in waypoints if _has_trait(w, "MARKETPLACE")]
    picks = {w.symbol: (w.x, w.y) for w in waypoints
             if w.type in SURVEYABLE_TYPES and not _has_trait(w, "STRIPPED")
             and any(distance((w.x, w.y), m) <= max_distance for m in markets)
             and reader.survey_count(waypoint=w.symbol, valid_at=now) < per_site}
    here = next(((w.x, w.y) for w in waypoints if w.symbol == start), (0, 0))
    return _tour(picks, here)


def _tour(points: dict[str, tuple[int, int]], here: tuple[int, int]) -> list[str]:
    order, left = [], dict(points)
    while left:
        nearest = min(left, key=lambda s: (distance(here, left[s]), s))
        order.append(nearest)
        here = left.pop(nearest)
    return order


def within_reach(reader: Any, system: str, ship: str, waypoints: list[str], one_way: bool = False) -> list[str]:
    """
    The `waypoints` the cached `ship` can reach and leave again, in their order: those it cruises to (keeping its
    escape, in the tank or as FUEL in the hold) first, then, with `one_way`, those only a DRIFT trip reaches. A ship
    the cache does not know (nothing to judge by) keeps them all.
    """
    cached = reader.ship(ship) if hasattr(reader, "ship") else None
    if cached is None or not waypoints:
        return list(waypoints)
    craft, stations = craft_of(cached.value, one_way), fuel_stations(reader, system)
    coords = cached_coords(reader, system)
    how = {w: site_access(coords, stations, w, craft) for w in waypoints}
    easy = [w for w in waypoints if how[w].how not in (None, "DRIFT")]
    return easy + [w for w in waypoints if how[w].how == "DRIFT" and how[w].reachable]
