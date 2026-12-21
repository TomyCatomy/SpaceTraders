"""`ApiUsageReader`: the stored minutes plus what the recorder has not flushed yet."""
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from runtime.api_usage.recorder import ApiUsageRecorder
from runtime.api_usage.stats import UsageKey, UsageStats
from runtime.api_usage.table import ApiUsageRow
from runtime.cache_tables.columns import UTCDateTime

UsageRows = list[tuple[UsageKey, UsageStats]]


@dataclass
class UsageTotals:
    """Every request ever recorded in this database."""
    requests: int
    rate_limited: int  # answered 429
    first_minute: datetime | None
    last_minute: datetime | None


class ApiUsageReader:
    def __init__(self, engine: Engine, recorder: ApiUsageRecorder | None = None):
        self.engine, self.recorder = engine, recorder

    def rows(self, since: datetime, until: datetime | None = None) -> UsageRows:
        """Every (key, stats) with `since`'s minute <= minute <= `until`, stored rows merged with pending ones."""
        start = since.replace(second=0, microsecond=0)
        query = select(ApiUsageRow).where(ApiUsageRow.minute >= start)
        if until is not None:
            query = query.where(ApiUsageRow.minute <= until)
        with Session(self.engine) as session:
            merged = {UsageKey(*(getattr(r, f) for f in UsageKey._fields)): UsageStats.of_row(r)
                      for r in session.scalars(query)}
        for key, stats in self._pending().items():
            if key.minute >= start and (until is None or key.minute <= until):
                merged.setdefault(key, UsageStats()).merge(stats)
        return sorted(merged.items())

    def totals(self) -> UsageTotals:
        query = select(func.sum(ApiUsageRow.count), func.min(ApiUsageRow.minute), func.max(ApiUsageRow.minute))
        limited = select(func.sum(ApiUsageRow.count)).where(ApiUsageRow.status_class == "429")
        with Session(self.engine) as session:
            count, first, last = session.execute(query).one()
            rate_limited = session.scalar(limited)
        totals = UsageTotals(count or 0, rate_limited or 0, _utc(first), _utc(last))
        for key, stats in self._pending().items():
            _add(totals, key, stats)
        return totals

    def _pending(self) -> dict[UsageKey, UsageStats]:
        return self.recorder.pending() if self.recorder is not None else {}


def _add(totals: UsageTotals, key: UsageKey, stats: UsageStats) -> None:
    totals.requests += stats.count
    totals.rate_limited += stats.count if key.status_class == "429" else 0
    totals.first_minute = min(filter(None, (totals.first_minute, key.minute)))
    totals.last_minute = max(filter(None, (totals.last_minute, key.minute)))


def _utc(value: datetime | None) -> datetime | None:
    """Aggregates bypass the column type, so SQLite hands back a naive datetime (or a string)."""
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return UTCDateTime().process_result_value(value, None) if value is not None else None
