"""The startup controller's wait for events in tests: no real time, so a loaded machine changes nothing."""
import asyncio

from runtime.events import RuntimeEvent, Subscription


async def next_event_or_idle(sub: Subscription, _seconds: float) -> RuntimeEvent | None:
    """The next event, or TimeoutError once the event loop has nothing left to run: the runtime under a FakeClock and
    a FakeServer waits for no timer and no I/O, so then no event will come until the controller does something."""
    loop = asyncio.get_running_loop()
    get = asyncio.ensure_future(sub.get())
    try:
        while True:
            await asyncio.sleep(0)
            if get.done():
                return get.result()
            if not loop._ready:  # CPython's queue of runnable callbacks; asyncio has no public "is idle"
                raise TimeoutError
    finally:
        get.cancel()
