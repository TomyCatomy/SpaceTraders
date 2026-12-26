"""When the controller looks again: a top-level actor finished, or `tick_seconds` of clock time passed."""
import asyncio
from collections.abc import Awaitable, Callable

from scripts.common.api.events import LAGGED, HqEvent, HqEvents
from scripts.common.runtime import HqRuntime

STEP, FINISHED, STARTED = "actor.step", "actor.finished", "actor.started"
NextEvent = Callable[[HqEvents, float], Awaitable[HqEvent | None]]


async def next_event_within(sub: HqEvents, seconds: float) -> HqEvent | None:
    """The next event (None once the stream ended); TimeoutError after `seconds` of real time without one."""
    return await asyncio.wait_for(sub.get(), seconds)


class Waker:
    """
    Wakes on HQ's events, never by polling the game: at once when a top-level actor finishes (a purchase, the
    extraction job, BuildGate) or `urgent` says so (asked at every event), else at the first step event once
    `tick_seconds` of the run's clock have passed (so it follows a FakeClock in tests), and at the latest after
    `tick_seconds` of real time without any event.
    Tests replace that real-time wait (`next_event`): HQ is idle when nothing is left to run.
    """

    def __init__(self, rt: HqRuntime, tick_seconds: float, next_event: NextEvent = next_event_within,
                 urgent: Callable[[], Awaitable[bool]] | None = None):
        self._urgent = urgent
        self._clock, self._tick, self._next_event = rt.clock, tick_seconds, next_event
        self._events = rt.hq.events([STEP, FINISHED, STARTED])
        self._last = self._clock.now()

    async def __aenter__(self) -> "Waker":
        await self._events.__aenter__()
        return self

    async def __aexit__(self, *exc) -> None:
        await self._events.__aexit__(*exc)

    async def wait(self) -> None:
        while not await self._woken():
            pass
        self._last = self._clock.now()

    async def _woken(self) -> bool:
        try:
            event = await self._next_event(self._events, self._tick)
        except TimeoutError:
            return True
        if event is None:  # the stream ended: HQ is stopping, or the connection dropped
            await asyncio.sleep(self._tick)
            return True
        if event.type == LAGGED:
            return True
        if event.type == FINISHED and event.parent_id is None:
            return True
        if self._urgent is not None and await self._urgent():
            return True
        return (self._clock.now() - self._last).total_seconds() >= self._tick
