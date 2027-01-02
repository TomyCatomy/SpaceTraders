"""CacheReader's trade records."""
from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import select

from runtime.cache.reader_outcomes import _OutcomeReader
from runtime.cache_tables import TradeRecordRow


class TradeRecord(BaseModel):
    """A transaction some agent's ship made (or a ship it bought), as a market or shipyard listed it."""
    at: datetime
    agent: str
    ship: str  # "" for a ship purchase
    system: str
    waypoint: str
    good: str  # the ship type for a ship purchase
    type: str  # PURCHASE, SELL or SHIP_PURCHASE
    units: int
    price_per_unit: int
    total_price: int


class _TradeRecordReader(_OutcomeReader):
    """Every trade record kept (runtime/cache_tables/trade_records.py)."""

    def trade_records(self, agent: str | None = None, ship: str | None = None, system: str | None = None,
                      since: datetime | None = None, limit: int | None = 1000) -> list[TradeRecord]:
        """Records matching the filters, newest first."""
        query = select(TradeRecordRow.__table__).order_by(TradeRecordRow.at.desc()).limit(limit)
        for column, value in ((TradeRecordRow.agent, agent), (TradeRecordRow.ship, ship),
                              (TradeRecordRow.system, system)):
            if value is not None:
                query = query.where(column == value)
        if since is not None:
            query = query.where(TradeRecordRow.at >= since)
        with self.engine.connect() as connection:
            return [TradeRecord.model_validate(row, from_attributes=True) for row in connection.execute(query)]
