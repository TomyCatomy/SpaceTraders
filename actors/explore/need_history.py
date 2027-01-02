"""What each system needed lately: a probe is taken from one only if it did without it all that time.

A system's need flips with its refresh tiers and with the stations the ranking asks for (`probe_floors`), so what
it lacks or has beyond its need this instant says nothing about the next hour. Shortfalls (and purchases) go by the
need now; taking a probe away goes by the most needed in the last `spare_after` seconds."""
from datetime import datetime, timedelta

from pydantic import BaseModel

SPARE_AFTER = 7200.0  # seconds
UNKNOWN = 10**6  # the history does not reach back far enough: every probe there counts as needed


class NeedHistory(BaseModel):
    """Mixed into ExploreState."""

    spare_after: float = SPARE_AFTER  # 0: the need now alone says which probes are spare
    need_seen: dict[str, dict[int, datetime]] = {}  # system -> need -> when last seen; only what no later one tops
    need_since: datetime | None = None  # the history is complete from here on ...
    need_at: datetime | None = None  # ... up to here, the last decision

    def recall(self, need: dict[str, int], now: datetime) -> dict[str, int]:
        """Note this decision's need; system -> the most it needed within the window (UNKNOWN: not yet known)."""
        window = timedelta(seconds=self.spare_after)
        if self.need_at is None or now - self.need_at > window:  # new, older store, or not watched for that long
            self.need_seen, self.need_since = {}, now
        self.need_at = now
        known = now - self.need_since >= window
        found: dict[str, int] = {}
        for system, count in need.items():
            higher = {n: at for n, at in self.need_seen.get(system, {}).items() if n > count and now - at < window}
            self.need_seen[system] = {**higher, count: now}
            found[system] = max(self.need_seen[system]) if known else UNKNOWN
        return found
