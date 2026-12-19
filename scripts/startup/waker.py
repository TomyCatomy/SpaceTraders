"""When the controller looks again: a top-level actor finished, or `tick_seconds` of clock time passed."""
import asyncio

from runtime.events import EventFilter, EventType
from scripts.startup.runtime import StartupRuntime

WATCHED = frozenset({EventType.STEP.value, EventType.FINISHED.value, EventType.STARTED.value})


class Waker:
    """
    Wakes on the event bus, never by polling the game: at once when a top-level actor finishes (a purchase, the
    extraction job, BuildGate), else at the first step event once `tick_seconds` of the runtime's clock have passed
    (so it follows a FakeClock in tests), and at the latest after `idle_seconds` of real time without any event.
    """

    def __init__(self, rt: StartupRuntime, tick_seconds: float, idle_seconds: float):
        self._clock, self._tick, self._idle = rt.clock, tick_seconds, idle_seconds
        self._sub = rt.supervisor.events.subscribe(EventFilter(types=WATCHED))
        self._last = self._clock.now()

    def __enter__(self) -> "Waker":
        return self

    def __exit__(self, *exc) -> None:
        self._sub.close()

    async def wait(self) -> None:
        while not await self._woken():
            pass
        self._last = self._clock.now()

    async def _woken(self) -> bool:
        try:
            event = await asyncio.wait_for(self._sub.get(), self._idle)
        except TimeoutError:
            return True
        if event is None:  # the bus closed: the runtime is stopping
            await asyncio.sleep(self._idle)
            return True
        if event.type is EventType.LAGGED:
            return True
        if event.type is EventType.FINISHED and event.parent_id is None:
            return True
        return (self._clock.now() - self._last).total_seconds() >= self._tick
