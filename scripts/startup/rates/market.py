"""What buying a gate material at a market does to its price, measured from the run's price history and ledger.

`step` is the median rise per full lot over our latest purchases whose next price was seen at once; `recovery` the
median rate, weighted by hours, at which the price's gap to `resting` closed between our purchases. Both lean on the
defaults while there is little data. `samples` counts the purchases and idle stretches behind them.
"""
from datetime import datetime
from typing import Any

from actors.supply.impact import price_now
from scripts.startup.rates.market_fit import Seen, fit
from scripts.startup.rates.model import MarketRate


def market_rate(reader: Any, good: str, market: str, resting: int, now: datetime) -> MarketRate | None:
    """The rate of `good` at `market` as of `now`; None if its price was never read there."""
    points = [p for p in reader.price_history(market, good, limit=None) if p.at <= now]
    if not points:
        return None
    measured = fit(_seen(reader, good, market, points, now), resting)
    last = points[-1]
    price = price_now(reader, market, good, last.purchase_price, last.at, measured.step, last.trade_volume, last.at)
    return MarketRate(good=good, market=market, price=round(price), resting=resting, lot=last.trade_volume,
                      step=measured.step, recovery=measured.recovery, samples=measured.samples)


def seen_between(reader: Any, good: str, market: str, since: datetime, until: datetime) -> list[Seen]:
    """The price reads and our purchases of `good` at `market` from `since` to `until`."""
    points = [p for p in reader.price_history(market, good, since=since, limit=None) if p.at <= until]
    return [s for s in _seen(reader, good, market, points, until) if s.at >= since]


def _seen(reader: Any, good: str, market: str, points: list[Any], now: datetime) -> list[Seen]:
    """The price reads and our purchases as one list of prices."""
    reads = [Seen(p.at, p.purchase_price, p.trade_volume) for p in points]
    buys = [Seen(e.at, -e.amount / e.units, units=e.units) for e in reader.ledger(None, limit=None)
            if e.kind == "PURCHASE" and e.waypoint == market and e.good == good and e.units > 0 and e.amount < 0
            and e.at <= now]
    return reads + buys
