"""CacheReader's observed jump cooldowns."""
from sqlalchemy import select
from sqlalchemy.orm import Session

from runtime.cache.reader_history import _HistoryReader
from runtime.cache_tables import JumpCooldownRow


class _JumpReader(_HistoryReader):
    """Jump cooldowns our jumps reported (runtime/cache_tables/jumps.py)."""

    def jump_cooldown(self, origin: str | None = None, dest: str | None = None) -> int | None:
        """Seconds of the latest observed jump cooldown: that of `origin` -> `dest` (systems) if one was observed,
        else the most recent of any jump; None if no jump was ever observed."""
        with Session(self.engine) as session:
            if origin is not None and dest is not None:
                row = session.get(JumpCooldownRow, (origin, dest))
                if row is not None:
                    return row.seconds
            return session.scalars(select(JumpCooldownRow.seconds)
                                   .order_by(JumpCooldownRow.observed_at.desc()).limit(1)).first()
