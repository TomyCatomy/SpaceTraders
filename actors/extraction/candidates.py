"""Which asteroids to survey before choosing a mining site (pure over a CacheReader)."""
from datetime import datetime
from typing import Any

from actors.extraction.access import craft_of, flight_seconds, fuel_stations, site_access
from actors.extraction.rank import good_values
from actors.routing import distance
from actors.survey import SURVEYABLE_TYPES, TRAIT_GOODS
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


def quickest_first(reader: Any, system: str, ship: str, waypoints: list[str], count: int = 1) -> list[str]:
    """
    The `count` of `waypoints` the cached `ship` flies to soonest (the first stops of `count` surveyors sharing the
    tour), then the others in a nearest-neighbour tour from the quickest. By flight time, not distance: a farther
    site with fuel on the way to it leaves less to DRIFT. A ship the cache does not know keeps the order.
    """
    cached = reader.ship(ship) if hasattr(reader, "ship") else None
    if cached is None:
        return list(waypoints)
    craft, stations = craft_of(cached.value), fuel_stations(reader, system)
    coords = cached_coords(reader, system)
    start, fuel = cached.value.nav.route.destination.symbol, cached.value.fuel.current
    seconds = {w: flight_seconds(coords, stations, start, w, craft, fuel) for w in waypoints}
    first = sorted((w for w in waypoints if seconds[w] is not None), key=lambda w: (seconds[w], w))[:count]
    if not first:
        return list(waypoints)
    rest = {w: coords[w] for w in waypoints if w not in first and w in coords}
    return first + _tour(rest, coords[first[0]])


def most_promising(reader: Any, system: str, waypoints: list[str], limit: int,
                   wanted: tuple[str, ...] = ()) -> list[str]:
    """
    The `limit` of `waypoints` likely worth mining, best first (ties keep their order): first, one for each of the
    `wanted` goods its deposit traits suggest (`TRAIT_GOODS`), then by the mean positive net value of those goods
    hauled from there (`good_values`).
    """
    cached = reader.waypoints(system)
    traits = {w.symbol: [t.symbol for t in w.traits or []] for w in (cached.value if cached else [])}
    goods = {w: {g for t in traits.get(w, []) for g in TRAIT_GOODS.get(t, ())} for w in waypoints}

    def promise(site: str) -> float:
        values = good_values(reader, system, site)
        return sum(max(0.0, values.get(g, 0.0)) for g in goods[site]) / max(1, len(goods[site]))

    best = sorted(waypoints, key=lambda w: -promise(w))
    picks, missing = [], set(wanted)
    while len(picks) < limit and (found := [w for w in best if w not in picks and goods[w] & missing]):
        pick = max(found, key=lambda w: len(goods[w] & missing))
        picks.append(pick)
        missing -= goods[pick]
    return (picks + [w for w in best if w not in picks])[:limit]


def near(reader: Any, system: str, ship: str | None, waypoints: list[str], within: float) -> list[str]:
    """The `waypoints` the cached `ship` flies to within `within` seconds; all of them if it is unknown or none is."""
    cached = reader.ship(ship) if ship and hasattr(reader, "ship") else None
    if cached is None:
        return waypoints
    craft, stations = craft_of(cached.value, True), fuel_stations(reader, system)
    coords, start = cached_coords(reader, system), cached.value.nav.route.destination.symbol
    seconds = {w: flight_seconds(coords, stations, start, w, craft, cached.value.fuel.current) for w in waypoints}
    return [w for w in waypoints if seconds[w] is not None and seconds[w] <= within] or waypoints


def tour_in_reach(reader: Any, system: str, ship: str, candidates: list[str], one_way: bool,
                  heads: int, limit: int | None = None, wanted: tuple[str, ...] = ()) -> list[str]:
    """The survey tour of the `candidates`: those `within_reach` (with `limit`, only the `most_promising`), the
    `heads` soonest flown to leading."""
    reach = within_reach(reader, system, ship, candidates, one_way)
    if limit:
        reach = most_promising(reader, system, reach, limit, wanted)
    return quickest_first(reader, system, ship, reach, heads)
