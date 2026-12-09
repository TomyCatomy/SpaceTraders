"""Sell-here sites: the markets the extractors sell at themselves, the check that one exists, the goods' values."""
from datetime import datetime
from typing import Any, Iterable

from actors.extract import SIPHON
from actors.extraction.nearby import SELL_HERE_DISTANCE, nearby_markets
from actors.extraction.rank import LISTED_VALUE, SIPHON_GOODS
from actors.multi_ship import AllocationError


class NoSaleMarket(AllocationError):
    """A sell-here site with no known market nearby that buys what it yields."""


def site_goods(reader: Any, waypoint: str, mode: str, now: datetime, seen: Iterable[str] = ()) -> list[str]:
    """What the site is known to yield: the gases (SIPHON), else its valid surveys' deposits; plus `seen`."""
    found = set(SIPHON_GOODS) if mode == SIPHON else {
        d for v in reader.surveys(waypoint=waypoint, valid_at=now) for d in v.deposits}
    return sorted(found | set(seen))


def resolve_sell_at(reader: Any, system: str | None, waypoint: str, mode: str, now: datetime,
                    seen: Iterable[str] = ()) -> list[str]:
    """The markets within SELL_HERE_DISTANCE of the site that list a good it yields, nearest first; NoSaleMarket if
    none (or no cache, or the site's yield is unknown: survey an asteroid first)."""
    if reader is None or not hasattr(reader, "surveys") or system is None:
        raise NoSaleMarket(f"sell_here at {waypoint}: no cache to find a market in")
    goods = site_goods(reader, waypoint, mode, now, seen)
    near = nearby_markets(reader, system, waypoint, goods)
    if not near:
        raise NoSaleMarket(f"sell_here at {waypoint}: no known market within {SELL_HERE_DISTANCE:g} units buys any "
                           f"of {goods or 'its goods (unknown: survey it first)'}")
    return [m for m, _ in near]


def sale_values(reader: Any, system: str, markets: list[str], goods: Iterable[str]) -> dict[str, float]:
    """good -> the best known sell price at `markets` (no hauling: the extractor sells there itself); goods those
    markets only list are worth LISTED_VALUE. Others are not in it (the extractor jettisons them)."""
    values: dict[str, float] = {}
    for q in reader.system_prices(system):
        if q.market in markets and q.sell_price > 0:
            values[q.good] = max(values.get(q.good, 0.0), float(q.sell_price))
    for good in goods:
        if good not in values and set(reader.markets_trading(good, system=system)) & set(markets):
            values[good] = LISTED_VALUE
    return values
