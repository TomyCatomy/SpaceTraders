"""What buying a gate material at a market does to its price, measured from the run's price history and ledger.

`step` is the median rise per full lot over our latest purchases whose next price was seen at once; `recovery` the
median rate, weighted by hours, at which the price's gap to `resting` closed between our purchases. Both lean on the
defaults while there is little data. `samples` counts the purchases and idle stretches behind them.
"""
from datetime import datetime

from scripts.startup.api import HqClient, PricePoint
from scripts.startup.rates.market_fit import Seen, fit
from scripts.startup.rates.model import MarketRate


async def market_rate(hq: HqClient, good: str, market: str, resting: int, now: datetime) -> MarketRate | None:
    """The rate of `good` at `market` as of `now`; None if its price was never read there."""
    points = [p for p in await hq.price_history(market, good) if p.at <= now]
    if not points:
        return None
    measured = fit(await _seen(hq, good, market, points, now), resting)
    price = await hq.price_now(market, good, measured.step)
    return MarketRate(good=good, market=market, price=round(price), resting=resting, lot=points[-1].trade_volume,
                      step=measured.step, recovery=measured.recovery, samples=measured.samples)


async def seen_between(hq: HqClient, good: str, market: str, since: datetime, until: datetime) -> list[Seen]:
    """The price reads and our purchases of `good` at `market` from `since` to `until`."""
    points = [p for p in await hq.price_history(market, good, since=since) if p.at <= until]
    return [s for s in await _seen(hq, good, market, points, until) if s.at >= since]


async def _seen(hq: HqClient, good: str, market: str, points: list[PricePoint], now: datetime) -> list[Seen]:
    """The price reads and our purchases as one list of prices."""
    reads = [Seen(p.at, p.purchase_price, p.trade_volume) for p in points]
    buys = [Seen(e.at, -e.amount / e.units, units=e.units)
            for e in await hq.ledger(kind="PURCHASE", waypoint=market, good=good)
            if e.units > 0 and e.amount < 0 and e.at <= now]
    return reads + buys
