"""Trade constants and quotes: what each market buys and sells, read from the cache."""
from datetime import datetime, timedelta
from typing import Any, Iterable

from pydantic import BaseModel

from models.systems.market import Market

PRICE_MAX_AGE = timedelta(hours=1)  # known prices older than this are ignored


DEFAULT_MIN_PROFIT = 500  # credits per round


MAX_BATCHES = 3  # at most this many tradeVolume transactions per side and round


PRICE_STEP = 0.05  # assumed price move per tradeVolume transaction: +5% buying, -5% selling


DEFAULT_FUEL_PRICE = 100  # credits per market unit of FUEL (100 tank units) when no FUEL price is known


DEFAULT_SPEED = 30  # engine speed the job factory assumes (it only ranks; the actor uses the ship's)


# Docking, market reads and transactions per round, for the profit per hour. Measured live (X1-AN9, 14 legs of light
# shuttles): each stop adds 1-3 s to the flight formula's time, so about 5 s for a round's two stops (it was 60).
ROUND_OVERHEAD_SECONDS = 5


MAX_REPLANS = 3  # plans dropped per round because the margin vanished, before the actor gives up


NO_TRADE_COOLDOWN = timedelta(minutes=30)  # how long the job declines a ship whose run found nothing to trade


BUYABLE = frozenset({"EXPORT", "EXCHANGE"})  # imports are not sold to us (as for contracts)


class TradeError(Exception):
    """The trade cannot go on (e.g. the sell market does not trade the good). Permanent."""


class Quote(BaseModel):
    """A good's prices at a market, as seen at `at`."""
    market: str
    good: str
    listing: str  # EXPORT / IMPORT / EXCHANGE
    purchase_price: int  # what we pay per unit
    sell_price: int  # what we get per unit
    trade_volume: int  # most units per transaction
    at: datetime


def merge_quotes(*sources: Iterable[Quote]) -> list[Quote]:
    """The newest quote per (market, good) of all sources."""
    best: dict[tuple[str, str], Quote] = {}
    for source in sources:
        for q in source:
            key = (q.market, q.good)
            if key not in best or q.at > best[key].at:
                best[key] = q
    return list(best.values())


def fuel_price_of(quotes: Iterable[Quote]) -> int:
    """The cheapest known price of FUEL where it is sold, else DEFAULT_FUEL_PRICE."""
    prices = [q.purchase_price for q in quotes if q.good == "FUEL" and q.listing in BUYABLE]
    return min(prices, default=DEFAULT_FUEL_PRICE)


def market_quotes(market: Market, at: datetime) -> list[Quote]:
    """The quotes of a market read (none if it was read without a ship there)."""
    return [Quote(market=market.symbol, good=g.symbol, listing=g.type, purchase_price=g.purchasePrice,
                  sell_price=g.sellPrice, trade_volume=g.tradeVolume, at=at) for g in market.tradeGoods or []]


def cached_quotes(reader: Any, system: str, since: datetime | None) -> list[Quote]:
    """Known prices of `system` from a CacheReader (runtime/cache.py); [] without one."""
    if reader is None or not hasattr(reader, "system_prices"):
        return []
    return [Quote(market=p.market, good=p.good, listing=p.listing, purchase_price=p.purchase_price,
                  sell_price=p.sell_price, trade_volume=p.trade_volume, at=p.prices_at)
            for p in reader.system_prices(system, since=since) if p.trade_volume]


def cached_coords(reader: Any, system: str) -> dict[str, tuple[int, int]]:
    """Waypoint coordinates of `system` from the cache: every waypoint if the full list is cached, else markets."""
    full = reader.waypoints(system)
    waypoints = full.value if full is not None else reader.waypoints_with_trait(system, "MARKETPLACE")
    return {w.symbol: (w.x, w.y) for w in waypoints}
