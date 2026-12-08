"""One subscriber's bounded queue: drops and sends `lagged` instead of blocking."""
import asyncio
from collections import deque
from typing import TYPE_CHECKING, Any

from runtime.events.types import EventFilter, EventType, RuntimeEvent

if TYPE_CHECKING:
    from runtime.events.bus import EventBus


class Subscription:
    """A subscriber's bounded queue. Read with `await get()` (None once the bus or the subscription is closed) or
    `async for`. `close()` (or leaving `with`) unsubscribes."""

    def __init__(self, bus: "EventBus", event_filter: EventFilter, max_queued: int, include_state: bool):
        self.filter = event_filter
        self.include_state = include_state
        self.max_queued = max_queued
        self.dropped = 0  # events lost to a full queue, in total
        self._bus = bus
        self._items: deque[RuntimeEvent] = deque()
        self._lag = 0  # dropped since the last `lagged` event was delivered
        self._lag_seq = 0
        self._wake = asyncio.Event()
        self.closed = False

    def _offer(self, event: RuntimeEvent) -> None:
        if self.closed or not self.filter.matches(event):
            return
        if self._lag or len(self._items) >= self.max_queued:
            self._lag += 1
            self._lag_seq = event.seq
            self.dropped += 1
        else:
            self._items.append(event)
        self._wake.set()

    def get_nowait(self) -> RuntimeEvent | None:
        """The next event, or None if none is queued."""
        if self._items:
            return self._items.popleft()
        if self._lag:
            lagged = RuntimeEvent(type=EventType.LAGGED, seq=self._lag_seq, at=self._bus.now(),
                                  detail={"dropped": self._lag})
            self._lag = 0
            return lagged
        return None

    async def get(self) -> RuntimeEvent | None:
        """Wait for the next event; None once closed (queued events are delivered first)."""
        while True:
            event = self.get_nowait()
            if event is not None:
                return event
            if self.closed:
                return None
            self._wake.clear()
            await self._wake.wait()

    def close(self) -> None:
        self._bus.unsubscribe(self)

    def _closed_by_bus(self) -> None:
        self.closed = True
        self._wake.set()

    def __enter__(self) -> "Subscription":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __aiter__(self) -> "Subscription":
        return self

    async def __anext__(self) -> RuntimeEvent:
        event = await self.get()
        if event is None:
            raise StopAsyncIteration
        return event
