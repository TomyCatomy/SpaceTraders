"""Which asteroids to survey before choosing a mining site (pure over a CacheReader)."""
from datetime import datetime
from typing import Any

from actors.routing import distance
from actors.survey import SURVEYABLE_TYPES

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
