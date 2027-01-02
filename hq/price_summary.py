"""Summaries of the price history, so a client need not fetch every point: lowest prices, and what stood still."""
from collections import defaultdict
from datetime import datetime

from pydantic import BaseModel

from runtime.cache import PricePoint


class MarketReads(BaseModel):
    """A market's latest priced reads (at most `last` of them): how many, over how long, and whether any differs."""
    market: str
    reads: int
    span_seconds: float
    unchanged: bool


def market_reads(points: list[PricePoint], last: int) -> list[MarketReads]:
    """Per market, its last `last` reads (the points sharing a read time), judged."""
    grouped: dict[str, dict[datetime, list]] = defaultdict(lambda: defaultdict(list))
    for p in points:
        grouped[p.market][p.at].append((p.good, p.purchase_price, p.sell_price, p.supply, p.activity))
    return [_judged(market, sorted(by_at.items())[-last:]) for market, by_at in sorted(grouped.items())]


def _judged(market: str, reads: list[tuple[datetime, list]]) -> MarketReads:
    signatures = [sorted(rows, key=lambda r: r[0]) for _, rows in reads]
    return MarketReads(market=market, reads=len(reads), span_seconds=(reads[-1][0] - reads[0][0]).total_seconds(),
                       unchanged=all(s == signatures[0] for s in signatures))


def lowest_prices(points: list[PricePoint]) -> dict[str, int]:
    """Per good the lowest purchase price any read showed (unpriced ones left out)."""
    lows: dict[str, int] = {}
    for p in points:
        if p.purchase_price > 0:
            lows[p.good] = min(p.purchase_price, lows.get(p.good, p.purchase_price))
    return lows
