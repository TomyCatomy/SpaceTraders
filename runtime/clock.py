"""Injectable time source, so tests never wait for real transit times or rate limits."""
import asyncio
from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    def now(self) -> datetime:
        """Current time as a timezone-aware UTC datetime."""

    async def sleep(self, seconds: float) -> None: ...


async def sleep_until(clock: Clock, when: datetime | None) -> None:
    if when is None:
        return
    delay = (when - clock.now()).total_seconds()
    if delay > 0:
        await clock.sleep(delay)


class RealClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class FakeClock:
    """
    Virtual time. `sleep` jumps time forward instead of waiting, then yields once so other tasks run.

    Concurrent sleepers each jump the shared time forward, so with many tasks time only approximates real
    ordering; that is fine for tests that check outcomes, not exact timings.
    """

    def __init__(self, start: datetime = datetime(2026, 1, 1, tzinfo=UTC)):
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)

    async def sleep(self, seconds: float) -> None:
        if seconds > 0:
            self.advance(seconds)
        await asyncio.sleep(0)
