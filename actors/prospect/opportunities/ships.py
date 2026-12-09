"""Ship prices per type at every known yard, the cheapest, and the outliers (pure over a CacheReader)."""
import statistics
from datetime import datetime, timedelta
from typing import Any

from actors.prospect.opportunities.models import ShipTypePrices, YardPrice

OUTLIER_FACTOR = 3.0  # live: probes at 216-237k in one system against 21-34k elsewhere


def ship_prospects(reader: Any, now: datetime, system: str | None = None, ship_type: str | None = None,
                   max_age: timedelta | None = None, factor: float = OUTLIER_FACTOR) -> list[ShipTypePrices]:
    """Each ship type's last known price at every yard (seen within `max_age`), cheapest first; a yard is an outlier
    above `factor` x the type's median or below the median / `factor`. `system`: only types sold there (the median
    and the outliers still over every yard). Widest spread first."""
    since = None if max_age is None else now - max_age
    by_type: dict[str, list] = {}
    for p in reader.ship_prices(ship_type, since=since):
        by_type.setdefault(p.ship_type, []).append(p)
    found = [_type(t, ps, factor) for t, ps in sorted(by_type.items())
             if system is None or any(p.system == system for p in ps)]
    return sorted(found, key=lambda t: (-t.spread, t.ship_type))


def _type(ship_type: str, prices: list, factor: float) -> ShipTypePrices:
    median = statistics.median(p.purchase_price for p in prices)
    yards = [YardPrice(shipyard=p.shipyard, system=p.system, price=p.purchase_price, prices_at=p.prices_at,
                       ratio_to_median=round(p.purchase_price / median, 2) if median else 0.0,
                       outlier=_outlier(p.purchase_price, median, factor)) for p in prices]
    yards.sort(key=lambda y: (y.price, y.shipyard))
    return ShipTypePrices(ship_type=ship_type, yards=yards, cheapest=yards[0], median=median,
                          spread=round(yards[-1].price / max(1, yards[0].price), 2),
                          outliers=sum(y.outlier is not None for y in yards),
                          oldest_price_at=min(y.prices_at for y in yards))


def _outlier(price: int, median: float, factor: float) -> str | None:
    if price > factor * median:
        return "high"
    return "low" if price * factor < median else None
