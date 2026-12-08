"""EventBus: publishes to every subscription, keeps a short history for replay."""
import logging
from collections import deque
from datetime import datetime
from uuid import uuid4

from runtime.clock import Clock, RealClock
from runtime.events.subscription import Subscription
from runtime.events.types import ANY, EventFilter, RuntimeEvent

log = logging.getLogger(__name__)


class EventBus:
    """Fan-out of `RuntimeEvent`s to subscribers; see the module docstring."""

    def __init__(self, clock: Clock | None = None, history: int = 1000, max_queued: int = 1000):
        self.epoch = uuid4().hex[:8]
        self.max_queued = max_queued
        self._clock = clock or RealClock()
        self._seq = 0
        self._history: deque[RuntimeEvent] = deque(maxlen=history)
        self._subscribers: list[Subscription] = []
        self.closed = False

    @property
    def seq(self) -> int:
        """The sequence number of the last published event (0: none yet)."""
        return self._seq

    @property
    def subscribers(self) -> int:
        return len(self._subscribers)

    @property
    def wants_state(self) -> bool:
        """Whether any subscriber asked for whole states (publishers skip the dump otherwise)."""
        return any(sub.include_state for sub in self._subscribers)

    def now(self) -> datetime:
        return self._clock.now()

    def publish(self, event: RuntimeEvent) -> RuntimeEvent:
        """Number the event, keep it in the history and queue it for every matching subscriber. Never blocks."""
        self._seq += 1
        event.seq = self._seq
        self._history.append(event)
        for sub in list(self._subscribers):
            sub._offer(event)
        return event

    def subscribe(self, event_filter: EventFilter = ANY, max_queued: int | None = None,
                  include_state: bool = False) -> Subscription:
        """A new subscription; it gets the events published from now on. On a closed bus it is closed at once."""
        sub = Subscription(self, event_filter, max_queued or self.max_queued, include_state)
        if self.closed:
            sub._closed_by_bus()
        else:
            self._subscribers.append(sub)
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        """Stop delivering to `sub` (idempotent); a reader waiting on it gets None."""
        if sub in self._subscribers:
            self._subscribers.remove(sub)
        sub._closed_by_bus()

    def since(self, seq: int) -> list[RuntimeEvent] | None:
        """The events after `seq`, or None if the history no longer reaches back that far (or `seq` is from the
        future, e.g. another epoch): then the caller must resync from a snapshot."""
        if seq > self._seq or seq < 0:
            return None
        oldest = self._history[0].seq if self._history else self._seq + 1
        if seq < oldest - 1:
            return None
        return [event for event in self._history if event.seq > seq]

    def close(self) -> None:
        """End every subscription (readers get their queued events, then None). Later publishes are still numbered
        and kept in the history; later subscriptions start closed."""
        self.closed = True
        for sub in list(self._subscribers):
            self.unsubscribe(sub)
