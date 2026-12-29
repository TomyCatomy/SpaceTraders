"""What the learned read targets need of the past, read from the cache: price changes, our visits, others' trades."""
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.engine import Engine

from actors.market_rank.frequent import visits
from actors.market_rank.use import History
from actors.market_rank.weights import RankWeights
from actors.scout.worth import FUEL_GOODS
from runtime.cache_tables import LedgerRow, PriceHistoryRow, ShipRow, TradeRecordRow

MATERIAL = 0.03  # a price moved by more than this is a change
LONGEST_GAP = 12.0  # hours of watching a gap between two reads counts for at most


def history(engine: Engine, now: datetime, w: RankWeights) -> History:
    with engine.connect() as db:
        rates = _rates(db, now - timedelta(hours=24))
        trades = _trades(db, now - timedelta(hours=48))
        recent = [t for t in trades if t[2] >= now - timedelta(hours=12)]
        others = _others(db, now - timedelta(hours=24))
    return History(rates, visits(trades, w), visits(recent, w), others)


def _moved(before: int, after: int) -> bool:
    return abs(after - before) > MATERIAL * max(1, before)


def _rates(db, since: datetime) -> dict[str, float]:
    """Market -> (reads that showed a material change + 1) / (hours watched + 8)."""
    row = PriceHistoryRow
    over = {"partition_by": [row.market, row.good], "order_by": row.at}
    query = select(row.market, row.at, row.purchase_price, row.sell_price,
                   func.lag(row.purchase_price).over(**over), func.lag(row.sell_price).over(**over),
                   func.lag(row.at, 1, type_=row.at.type).over(**over))
    query = query.where(row.at >= since, row.good.not_in(FUEL_GOODS))
    reads: dict[tuple[str, datetime], tuple[bool, float]] = {}
    for market, at, buy, sell, old_buy, old_sell, before in db.execute(query):
        if before is None:
            continue
        changed = _moved(old_buy, buy) or _moved(old_sell, sell)
        was = reads.get((market, at), (False, LONGEST_GAP))
        reads[market, at] = was[0] or changed, min(was[1], (at - before).total_seconds() / 3600)
    changes: dict[str, int] = {}
    hours: dict[str, float] = {}
    for (market, _), (changed, watched) in reads.items():
        changes[market] = changes.get(market, 0) + changed
        hours[market] = hours.get(market, 0.0) + watched
    return {m: (changes[m] + 1) / (hours[m] + 8) for m in changes}


def _trades(db, since: datetime) -> list[tuple[str, str, datetime]]:
    row = LedgerRow
    rows = db.execute(select(row.ship, row.waypoint, row.at, row.kind, row.good).where(row.at >= since))
    return [(ship, market, at) for ship, market, at, kind, good in rows
            if kind in ("PURCHASE", "SELL") and good not in FUEL_GOODS]


def _others(db, since: datetime) -> dict[str, int]:
    """Market -> the trades other agents made there (ours: the agents our ships are named after)."""
    ours = {symbol.rsplit("-", 1)[0] for symbol, in db.execute(select(ShipRow.symbol))}
    row = TradeRecordRow
    query = select(row.waypoint, func.count()).where(row.at >= since, row.agent.not_in(ours)).group_by(row.waypoint)
    return dict(db.execute(query).all())
