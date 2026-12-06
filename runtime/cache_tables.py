"""
Tables of the `cache` schema (runtime/db.py): copies of game data, rebuildable from the API at any time.

Only a placeholder `ships` table exists so far, so that the join path from the runtime schema (leases) to ship data
exists and is tested (`StateStore.lease_holders_with_ships()`). The cache workstream owns this module: it may
change these columns freely (no migrations: delete `state.cache.db` after a change) and add its own tables here or
in modules of its own (subclass `CacheBase`).
"""
from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from runtime.db import CacheBase


class ShipRow(CacheBase):
    """The last known state of one of our ships. Placeholder schema: the ship as API JSON plus when it was read."""
    __tablename__ = "ships"

    symbol: Mapped[str] = mapped_column(String, primary_key=True)
    data: Mapped[str] = mapped_column(Text)  # models.fleet.ship.Ship as JSON
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
