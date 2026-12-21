"""The opportunity log: one row per materialized opportunity, its expected profit and (once known) its actual."""
from datetime import datetime

from sqlalchemy import Float, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class OutcomeRow(CacheBase):
    """
    What was expected of an opportunity when it was taken, and what the ledger says it made (runtime/outcomes/).
    `key` makes a replayed write a no-op. `actual` is the ledger's net for `operation_id` (and `ship`, when the
    opportunity is one ship's round) between `started_at` and `finished_at`. History like the ledger: not rebuildable.
    """
    __tablename__ = "outcomes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String, unique=True)
    kind: Mapped[str] = mapped_column(String, index=True)  # trade, contract, supply_market, extraction, gate, purchase
    operation_id: Mapped[str] = mapped_column(String, index=True)
    ship: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="open")  # open, done, failed, stopped
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    expected: Mapped[int | None] = mapped_column(Integer, nullable=True)  # credits (None: no estimate)
    expected_per_hour: Mapped[float | None] = mapped_column(Float, nullable=True)
    source: Mapped[str | None] = mapped_column(String, nullable=True)  # prospect, planner, measured, model, cap
    inputs: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON: the estimate's key inputs
    actual: Mapped[int | None] = mapped_column(Integer, nullable=True)  # fixed when finished
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
