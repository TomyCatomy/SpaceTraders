"""48 hours of price history for every market good: a seeded walk back from the current price (history/walk.py)."""
import random
from datetime import datetime

from sqlalchemy.orm import Session

from runtime.cache import SqlFetchCache
from runtime.cache_tables import PriceHistoryRow
from scripts.ui_demo.history.walk import walk
from scripts.ui_demo.world import DemoServer
from scripts.ui_demo.world.goods import SUPPLY


def seed_prices(cache: SqlFetchCache, server: DemoServer, now: datetime) -> None:
    rows = []
    for waypoint, good in server.base_prices:
        info = server.waypoints[waypoint].goods[good]
        supply, activity = SUPPLY[info.type]
        for at, factor in walk(random.Random(f"{waypoint}:{good}:history"), info.type, now):
            rows.append(PriceHistoryRow(market=waypoint, good=good, at=at, system=waypoint.rsplit("-", 1)[0],
                                        purchase_price=round(info.price * factor),
                                        sell_price=round(info.sell_price * factor),
                                        trade_volume=info.volume, supply=supply, activity=activity))
    with Session(cache.engine) as session, session.begin():
        session.add_all(rows)
