"""Price history: every priced market read, one row per good, to see how markets move and recover over time."""
from datetime import datetime

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class PriceHistoryRow(CacheBase):
    """
    A good's prices at a market as one read showed them (only reads with trade goods, i.e. made while one of our
    ships was there). Keyed by (market, good, at), so a replayed read writes the same row. Like the ledger, it is not
    rebuildable from the API: deleting `state.cache.db` loses it.
    """
    __tablename__ = "price_history"

    market: Mapped[str] = mapped_column(String, primary_key=True)
    good: Mapped[str] = mapped_column(String, primary_key=True, index=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True, index=True)
    system: Mapped[str] = mapped_column(String, index=True)
    purchase_price: Mapped[int] = mapped_column(Integer)
    sell_price: Mapped[int] = mapped_column(Integer)
    trade_volume: Mapped[int] = mapped_column(Integer)
    supply: Mapped[str | None] = mapped_column(String, nullable=True)
    activity: Mapped[str | None] = mapped_column(String, nullable=True)
