"""Markets next to an extraction site that buy what it yields, for sell-here sites (pure over a CacheReader)."""
from typing import Any, Iterable

from actors.routing import distance
from actors.trade import cached_coords

# A sell-here site's extractors sell at markets at most this far from the site (co-located markets are at distance
# 0: live, several gas giants share their coordinates with a marketplace). 10 units take a drone about 30 s in
# CRUISE, well inside one extraction cooldown (about 70 s), and cost 1 fuel.
SELL_HERE_DISTANCE = 10.0


def nearby_markets(reader: Any, system: str, site: str, goods: Iterable[str] | None,
                   max_distance: float = SELL_HERE_DISTANCE) -> list[tuple[str, float]]:
    """(market, distance) of the cached markets within `max_distance` of `site` listing any of `goods` (import,
    export or exchange; None: any cached market), nearest first. Needs the system's waypoints in the cache; no goods
    known: none."""
    coords = cached_coords(reader, system)
    if site not in coords:
        return []
    trading = set(reader.markets(system)) if goods is None else {
        m for good in goods for m in reader.markets_trading(good, system=system)}
    near = [(round(distance(coords[site], coords[m]), 2), m) for m in trading if m in coords]
    return [(m, d) for d, m in sorted(near) if d <= max_distance]


def market_here(near: list[tuple[str, float]]) -> str | None:
    """The market at the site's own coordinates, if any."""
    return next((m for m, d in near if d == 0), None)
