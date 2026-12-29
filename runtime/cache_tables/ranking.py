"""The history of the market-read ranking (`hq/ranking.py`): one row per addition to the queue."""
from datetime import datetime

from sqlalchemy import Boolean, Float, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class RankingRow(CacheBase):
    """What one addition queued, and the waterline it left (not rebuildable from the API; kept `KEEP`)."""
    __tablename__ = "market_ranking"

    at: Mapped[datetime] = mapped_column(UTCDateTime, primary_key=True)
    waterline: Mapped[float] = mapped_column(Float)  # the best score not queued
    waterline_market: Mapped[str | None] = mapped_column(String, nullable=True)
    queued: Mapped[int] = mapped_column(Integer)  # probe reads queued before the addition
    added: Mapped[int] = mapped_column(Integer)
    eligible: Mapped[int] = mapped_column(Integer)  # reads with a score that some probe could serve
    unserved: Mapped[int] = mapped_column(Integer)  # reads with a score in systems without a probe
    unserved_best: Mapped[float] = mapped_column(Float)
    milliseconds: Mapped[int] = mapped_column(Integer)  # reading and ranking


class MarketBaseRow(CacheBase):
    """A market's base score as last worked out, and whether it is to have a probe of its own."""
    __tablename__ = "market_base"

    market: Mapped[str] = mapped_column(String, primary_key=True)
    base: Mapped[float] = mapped_column(Float)
    station: Mapped[bool] = mapped_column(Boolean)
    at: Mapped[datetime] = mapped_column(UTCDateTime)


class MarketBasePricedRow(CacheBase):
    """A marketplace that had been priced when the base scores were last worked out."""
    __tablename__ = "market_base_priced"

    market: Mapped[str] = mapped_column(String, primary_key=True)


class ProbeFloorRow(CacheBase):
    """The fewest probes a system needs for its stations (read by the exploration, also right after a restart)."""
    __tablename__ = "probe_floors"

    system: Mapped[str] = mapped_column(String, primary_key=True)
    probes: Mapped[int] = mapped_column(Integer)
