"""The game's supply chain: one global row, as last read."""
from datetime import datetime

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class SupplyChainRow(CacheBase):
    """`GET /market/supply-chain` as returned (`data`: JSON), read at `fetched_at`. Always the row with `id` 1."""
    __tablename__ = "supply_chain"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    data: Mapped[str] = mapped_column(String)
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime)
