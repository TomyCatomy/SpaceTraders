"""How likely each market is to give a profitable trade inside its system (pure over the cache's last known reads)."""
from typing import Any, NamedTuple

from actors.scout.worth import FUEL_GOODS

NO_PAIR, NO_MARGIN, UNPRICED, PROFITABLE = range(4)


class Value(NamedTuple):
    """Higher is likelier. `tier`: a good pairs with another market and last showed a margin / has a price unknown /
    showed none; or nothing pairs (fuel goods never count). `credits`: what one transaction of each such good last
    earned (margin times the smaller trade volume)."""
    tier: int
    credits: int


def market_values(reader: Any, markets: list[str]) -> dict[str, Value]:
    """The value of every market of `markets` (one system's), from listings and last known prices of any age."""
    views = {m: view.market for m in markets if (view := reader.market(m)) is not None}
    sold, bought = _sides(views, "exports"), _sides(views, "imports")
    prices = {(m, g.symbol): g for m, market in views.items() for g in market.tradeGoods or []}
    best: dict[tuple[str, str], tuple[int, int]] = {}  # (market, good) -> the best pair it is a side of
    for good, sellers in sold.items():
        for src in sellers:
            for dst in bought.get(good, set()) - {src}:
                found = _pair(prices.get((src, good)), prices.get((dst, good)))
                for market in (src, dst):
                    best[market, good] = max(found, best.get((market, good), found))
    values = {m: Value(NO_PAIR, 0) for m in markets}
    for (market, _), (tier, credits) in best.items():
        values[market] = Value(max(tier, values[market].tier), values[market].credits + credits)
    return values


def _sides(views: dict[str, Any], side: str) -> dict[str, set[str]]:
    """Good (not fuel goods) -> the markets listing it on `side` or as an exchange."""
    found: dict[str, set[str]] = {}
    for name, market in views.items():
        for good in [*getattr(market, side), *market.exchange]:
            if good.symbol not in FUEL_GOODS:
                found.setdefault(good.symbol, set()).add(name)
    return found


def _pair(buy: Any, sell: Any) -> tuple[int, int]:
    if buy is None or sell is None:
        return UNPRICED, 0
    margin = sell.sellPrice - buy.purchasePrice
    if margin <= 0:
        return NO_MARGIN, 0
    return PROFITABLE, margin * min(buy.tradeVolume, sell.tradeVolume)
