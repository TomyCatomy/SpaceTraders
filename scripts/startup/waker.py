"""When the controller looks again: a top-level actor finished, or `tick_seconds` of clock time passed."""
import asyncio
from collections.abc import Awaitable, Callable

from runtime.events import EventFilter, EventType, RuntimeEvent, Subscription
from scripts.startup.runtime import StartupRuntime

WATCHED = frozenset({EventType.STEP.value, EventType.FINISHED.value, EventType.STARTED.value})
NextEvent = Callable[[Subscription, float], Awaitable[RuntimeEvent | None]]


async def next_event_within(sub: Subscription, seconds: float) -> RuntimeEvent | None:
    """The next event (None once the bus closed); TimeoutError after `seconds` of real time without one."""
    return await asyncio.wait_for(sub.get(), seconds)


class Waker:
    """
    Wakes on the event bus, never by polling the game: at once when a top-level actor finishes (a purchase, the
    extraction job, BuildGate), else at the first step event once `tick_seconds` of the runtime's clock have passed
    (so it follows a FakeClock in tests), and at the latest after `tick_seconds` of real time without any event.
    Tests replace that real-time wait (`next_event`): their runtime is idle when nothing is left to run.
    """

    def __init__(self, rt: StartupRuntime, tick_seconds: float, next_event: NextEvent = next_event_within):
        self._clock, self._tick, self._next_event = rt.clock, tick_seconds, next_event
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
            event = await self._next_event(self._sub, self._tick)
        except TimeoutError:
            return True
        if event is None:  # the bus closed: the runtime is stopping
            await asyncio.sleep(self._tick)
            return True
        if event.type is EventType.LAGGED:
            return True
        if event.type is EventType.FINISHED and event.parent_id is None:
            return True
        return (self._clock.now() - self._last).total_seconds() >= self._tick
