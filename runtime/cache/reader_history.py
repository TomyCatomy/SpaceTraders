"""CacheReader's price history queries."""
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select

from runtime.cache.reader_ledger import _LedgerReader
from runtime.cache_tables import PriceHistoryRow


class PricePoint(BaseModel):
    """A good's prices at a market as one read showed them."""
    market: str
    good: str
    at: datetime
    purchase_price: int
    sell_price: int
    trade_volume: int
    supply: str | None
    activity: str | None


class _HistoryReader(_LedgerReader):
    """Every priced read kept (runtime/cache_tables/history.py)."""

    def price_history(self, market: str | None = None, good: str | None = None, system: str | None = None,
                      since: datetime | None = None, limit: int | None = 1000,
                      offset: int = 0) -> list[PricePoint]:
        """Price points matching the filters, oldest first: the newest `limit` after skipping the newest `offset`."""
        newest = (PriceHistoryRow.at.desc(), PriceHistoryRow.market, PriceHistoryRow.good)
        query = select(PriceHistoryRow.__table__).order_by(*newest)
        query = query.limit(limit).offset(offset or None)
        for column, value in ((PriceHistoryRow.market, market), (PriceHistoryRow.good, good),
                              (PriceHistoryRow.system, system)):
            if value is not None:
                query = query.where(column == value)
        if since is not None:
            query = query.where(PriceHistoryRow.at >= since)
        with self.engine.connect() as connection:
            points = [PricePoint.model_validate(row, from_attributes=True) for row in connection.execute(query)]
        return points[::-1]
