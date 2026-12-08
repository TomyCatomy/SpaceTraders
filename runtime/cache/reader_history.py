"""CacheReader's price history queries."""
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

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
                      since: datetime | None = None, limit: int | None = 1000) -> list[PricePoint]:
        """Price points matching the filters, oldest first (the newest `limit` of them)."""
        query = select(PriceHistoryRow).order_by(PriceHistoryRow.at.desc()).limit(limit)
        for column, value in ((PriceHistoryRow.market, market), (PriceHistoryRow.good, good),
                              (PriceHistoryRow.system, system)):
            if value is not None:
                query = query.where(column == value)
        if since is not None:
            query = query.where(PriceHistoryRow.at >= since)
        with Session(self.engine) as session:
            points = [PricePoint.model_validate(row, from_attributes=True) for row in session.scalars(query)]
        return points[::-1]
