"""`ApiUsageRow`: the `runtime.api_usage` table, one row per minute and kind of request."""
from datetime import datetime

from sqlalchemy import Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import RuntimeBase


class ApiUsageRow(RuntimeBase):
    """
    Requests sent in one minute with the same endpoint template, method, priority, source and status class. In the
    runtime schema: request history cannot be rebuilt from the API, so it survives a deleted cache.
    """
    __tablename__ = "api_usage"

    minute: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True)  # the minute's start, UTC
    endpoint: Mapped[str] = mapped_column(String, primary_key=True)  # e.g. /my/ships/{ship}/navigate
    method: Mapped[str] = mapped_column(String, primary_key=True)
    priority: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String, primary_key=True)  # the top-level actor's kind; "" outside actors
    status_class: Mapped[str] = mapped_column(String, primary_key=True)  # 2xx, 3xx, 4xx, 429, 5xx or error
    count: Mapped[int] = mapped_column(Integer, default=0)
    latency_sum: Mapped[float] = mapped_column(Float, default=0.0)  # seconds
    latency_max: Mapped[float] = mapped_column(Float, default=0.0)
    wait_sum: Mapped[float] = mapped_column(Float, default=0.0)  # seconds queued in the scheduler
    wait_max: Mapped[float] = mapped_column(Float, default=0.0)
    wait_1s: Mapped[int] = mapped_column(Integer, default=0)  # requests queued at most 1 s
    wait_10s: Mapped[int] = mapped_column(Integer, default=0)  # ... at most 10 s
    wait_60s: Mapped[int] = mapped_column(Integer, default=0)  # ... at most 60 s
