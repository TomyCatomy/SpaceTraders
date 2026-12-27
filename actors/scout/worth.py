"""Which markets are worth re-reading, and how many probes a system needs for that (pure over the cache)."""
from datetime import timedelta
from typing import Any

from actors.scout.assign import _is_marketplace, _is_shipyard
from actors.scout.plan import probes_for
from actors.scout.tiers import Tiers
from models.systems.waypoint import Waypoint

FUEL_GOODS = frozenset({"FUEL", "ANTIMATTER", "HYDROCARBON"})  #: fuel, the gate's antimatter and what fuel is made of


def _listing(reader: Any, market: str) -> tuple[set[str], set[str]] | None:
    """(goods sold, goods bought) of a market read before; None while it was never read with prices."""
    view = reader.market(market)
    if view is None or view.prices_at is None:
        return None
    both = {g.symbol for g in view.market.exchange}
    return both | {g.symbol for g in view.market.exports}, both | {g.symbol for g in view.market.imports}


def idle_markets(reader: Any, waypoints: list[Waypoint]) -> set[str]:
    """Marketplaces not worth reading again: read once, and they trade fuel goods only (a shipyard there is read)."""
    found = set()
    for w in waypoints:
        listing = _listing(reader, w.symbol) if _is_marketplace(w) else None
        if listing is None or not (listing[0] | listing[1]) or (listing[0] | listing[1]) - FUEL_GOODS:
            continue
        yard = reader.shipyard(w.symbol) if _is_shipyard(w) else None
        if not _is_shipyard(w) or (yard is not None and yard.prices_at is not None):
            found.add(w.symbol)
    return found


def read_through(reader: Any, system: str) -> bool:
    """Whether every market of `system` was read with prices (and every shipyard at one with ship prices): nothing
    read later changes which of them are worth reading."""
    known = reader.waypoints(system)
    if known is None:
        return False
    for w in known.value:
        if not _is_marketplace(w):
            continue
        yard = reader.shipyard(w.symbol) if _is_shipyard(w) else None
        if _listing(reader, w.symbol) is None or (_is_shipyard(w) and (yard is None or yard.prices_at is None)):
            return False
    return True


def has_route(reader: Any, markets: list[str]) -> bool:
    """Whether some good other than fuel goods is sold at one market and bought at another (or any is unknown)."""
    listings = {m: _listing(reader, m) for m in markets}
    if any(found is None for found in listings.values()):
        return True
    return any(good not in FUEL_GOODS and any(good in other[1] for o, other in listings.items() if o != m)
               for m, (sold, _) in listings.items() for good in sold)


def worth_coords(reader: Any, waypoints: list[Waypoint]) -> dict[str, tuple[int, int]]:
    idle = idle_markets(reader, waypoints)
    return {w.symbol: (w.x, w.y) for w in sorted(waypoints, key=lambda w: w.symbol)
            if _is_marketplace(w) and w.symbol not in idle}


def probe_need(reader: Any, system: str, refresh: float, tiers: Tiers | None = None) -> int | None:
    """The probes `system` needs: the fewest that re-read every market worth it within `refresh` seconds; one where
    nothing can be traded inside it; none where the markets trade only fuel. None while its waypoints are not
    cached."""
    known = reader.waypoints(system)
    if known is None:
        return None
    coords = worth_coords(reader, known.value)
    if not coords:
        return 0
    if not has_route(reader, [w.symbol for w in known.value if _is_marketplace(w)]):
        return 1
    if tiers is not None:  # a market read every k rounds costs a k-th of a market read every round
        every = timedelta(seconds=refresh)
        weights = [1.0 if _listing(reader, m) is None else tiers.weight(m, every) for m in coords]
        refresh /= sum(weights) / len(weights)
    return probes_for(coords, refresh, 1, len(coords))[0]
