"""`ApiUsageRecorder`: aggregates the scheduler's `RequestRecord`s per minute in memory and flushes them in batches."""
import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from client.scheduler import RequestRecord
from runtime import db
from runtime.api_usage.stats import UsageKey, UsageStats, key_of
from runtime.api_usage.table import ApiUsageRow

FLUSH_SECONDS = 60.0
_log = logging.getLogger(__name__)


class ApiUsageRecorder:
    """
    A scheduler observer (`scheduler.add_observer(recorder)`): each request only updates an in-memory counter;
    `flush()` adds them to the `api_usage` rows in one transaction. `running()` flushes every `FLUSH_SECONDS` and
    once more on exit, so a clean shutdown loses nothing and a crash at most the last interval.
    """

    def __init__(self, engine: Engine):
        db.create_all(engine)  # creates the table in an existing database too (idempotent)
        self.engine = engine
        self._pending: dict[UsageKey, UsageStats] = {}

    def __call__(self, record: RequestRecord) -> None:
        self._pending.setdefault(key_of(record), UsageStats()).add(record)

    def pending(self) -> dict[UsageKey, UsageStats]:
        """What is not flushed yet (a copy)."""
        return {key: UsageStats(**vars(stats)) for key, stats in self._pending.copy().items()}

    def flush(self) -> int:
        """Write the pending counts; returns how many rows were touched. On a database error they stay pending."""
        batch, self._pending = self._pending, {}
        try:
            with Session(self.engine) as session, session.begin():
                for key, stats in batch.items():
                    _add_to_row(session, key, stats)
        except Exception:
            for key, stats in batch.items():
                self._pending.setdefault(key, UsageStats()).merge(stats)
            raise
        return len(batch)

    @asynccontextmanager
    async def running(self, interval: float = FLUSH_SECONDS) -> AsyncIterator["ApiUsageRecorder"]:
        task = asyncio.create_task(self._flush_every(interval), name="api-usage-flush")
        try:
            yield self
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.flush()

    async def _flush_every(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                self.flush()
            except Exception:
                _log.exception("api usage flush failed; kept for the next one")


def _add_to_row(session: Session, key: UsageKey, stats: UsageStats) -> None:
    row = session.get(ApiUsageRow, tuple(key))
    if row is None:
        row = ApiUsageRow(**key._asdict())
        session.add(row)
        stats.to_row(row)
        return
    total = UsageStats.of_row(row)
    total.merge(stats)
    total.to_row(row)
