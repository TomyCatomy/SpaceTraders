"""Trade records: the transactions market and shipyard reads show, every agent's, kept after the read is replaced."""
from datetime import datetime

from sqlalchemy import Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class TradeRecordRow(CacheBase):
    """
    One transaction as the API listed it: a market's PURCHASE / SELL (`good` the trade symbol) or a shipyard's
    SHIP_PURCHASE (`good` the ship type, `ship` empty, `units` 1). The primary key is the record's natural key, so
    reading it again adds nothing. `at` is the API's own timestamp. Append-only history: deleting `state.cache.db`
    loses it.
    """
    __tablename__ = "trade_records"
    __table_args__ = tuple(Index(f"ix_trade_records_{name}_at", name, "at") for name in ("agent", "ship", "system"))

    waypoint: Mapped[str] = mapped_column(String, primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True, index=True)
    agent: Mapped[str] = mapped_column(String, primary_key=True)
    ship: Mapped[str] = mapped_column(String, primary_key=True)
    good: Mapped[str] = mapped_column(String, primary_key=True)
    type: Mapped[str] = mapped_column(String, primary_key=True)
    system: Mapped[str] = mapped_column(String)
    units: Mapped[int] = mapped_column(Integer)
    price_per_unit: Mapped[int] = mapped_column(Integer)
    total_price: Mapped[int] = mapped_column(Integer)
