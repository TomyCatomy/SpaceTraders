"""Observed jump cooldowns: the reactor cooldown a jump's response reported, per pair of systems."""
from datetime import datetime

from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from runtime.cache_tables.columns import UTCDateTime
from runtime.db import CacheBase


class JumpCooldownRow(CacheBase):
    """
    The latest `cooldown.totalSeconds` a jump from `origin` system to `dest` system returned (one row per direction).
    Written by `SqlFetchCache.note_jump_cooldown`, read by `CacheReader.jump_cooldown`; planners use it instead of
    the DEFAULT_JUMP_COOLDOWN guess. Not rebuildable from the API (like the ledger): deleting `state.cache.db` loses it.
    """
    __tablename__ = "jump_cooldowns"

    origin: Mapped[str] = mapped_column(String, primary_key=True)
    dest: Mapped[str] = mapped_column(String, primary_key=True)
    seconds: Mapped[int] = mapped_column(Integer)
    observed_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
