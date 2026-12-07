"""
The event bus: what happens to the actors, pushed to whoever listens (e.g. HQ's `GET /events` stream).

The Supervisor owns one `EventBus` (`supervisor.events`) and publishes a `RuntimeEvent` when an actor starts or is
resumed from the store, after every committed step (`actor.step`), after every control change (`actor.paused`,
`actor.resumed`, `actor.cancelled`, `actor.updated`) and when a top-level actor finishes (`actor.finished`). The
dispatcher adds a few of its own (`dispatcher.*`). Listeners subscribe:

    with supervisor.events.subscribe(EventFilter(kinds=frozenset({"travel"}))) as sub:
        async for event in sub:     # ends when the bus is closed
            ...

Publishing never blocks and never raises into the actor: each subscription has a bounded queue, and a subscriber
that falls behind loses events instead of slowing anyone down. It then receives one `lagged` event (after the events
it did get, with `detail.dropped`) and should resync, e.g. from `GET /actors`; nothing more is queued for it until
it has read that `lagged` event, so the order is always: older events, `lagged`, newer events.

Every event gets a sequence number (`seq`, monotonic per bus); the bus keeps the last `history` events so that a
listener that reconnects can catch up (`since(seq)`), as long as it was not away too long. `epoch` changes with every
bus (every process), so a sequence number from before a restart is recognised as stale.

Events are informational: a step is committed (saved) before its event is published, so after a crash the store is
the truth and a few events may be missing or repeated. Waiting for an API request (`waiting_for` changes without a
commit) is not an event.
"""
import asyncio
import logging
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from runtime.clock import Clock, RealClock
from runtime.state import BaseState

log = logging.getLogger(__name__)


class EventType(StrEnum):
    STARTED = "actor.started"  # added, spawned or resumed from the store (`resumed`); also after a runner restart
    STEP = "actor.step"  # a step (or reconcile, or a failed attempt) was committed: phase, failures, busy_until...
    PAUSED = "actor.paused"
    RESUMED = "actor.resumed"  # un-paused (a restart from the store is STARTED with `resumed`)
    CANCELLED = "actor.cancelled"  # the cancel was applied; `actor.finished` follows when its task ends
    UPDATED = "actor.updated"  # any other control change (e.g. a new dispatcher policy)
    FINISHED = "actor.finished"  # DONE, FAILED or CANCELLED; its leases are released
    JOB_STARTED = "dispatcher.job_started"  # detail: ship, job, job_actor_id, job_kind
    SHIP_BACKOFF = "dispatcher.ship_backoff"  # a dispatcher job failed; detail: ship, job, failures, retry_after
    SHIP_HELD = "dispatcher.ship_held"  # a dispatcher job was cancelled; the ship waits for a new policy
    LAGGED = "lagged"  # this subscriber lost `detail.dropped` events: resync


class RuntimeEvent(BaseModel):
    """
    One event, JSON-ready. Actor events describe a top-level actor after the change: `phase` and `status` are the
    top-level node's; `summary` shows the active path of called sub-actors ("trade:BUY > travel:HOP > navigate:
    ORBIT"); `failures`, `busy_until` and `waiting_for` are the active (deepest) node's; `claims` are the resources the
    tree holds (empty once finished). `state` is the whole state, only for subscribers that asked for it.
    """
    seq: int = 0  # set by the bus
    type: EventType
    at: datetime
    actor_id: str | None = None
    kind: str | None = None
    parent_id: str | None = None
    phase: str | None = None
    status: str | None = None
    paused: bool = False
    resumed: bool = False  # STARTED: loaded from the store (or restarted), not new
    waiting_for: str | None = None
    busy_until: datetime | None = None
    failures: int = 0
    last_error: str | None = None
    error_code: int | None = None
    summary: str | None = None
    claims: list[str] = []
    detail: dict[str, Any] = {}
    state: dict[str, Any] | None = None

    @classmethod
    def for_actor(cls, type: EventType, state: BaseState, at: datetime, include_state: bool = False,
                  **fields: Any) -> "RuntimeEvent":
        path = state.active_path()
        leaf = path[-1]
        return cls(type=type, at=at, actor_id=state.actor_id, kind=state.kind, parent_id=state.parent_id,
                   phase=str(state.phase), status=state.status.value, paused=state.paused,
                   waiting_for="paused" if state.paused and not state.finished else leaf.waiting_for,
                   busy_until=leaf.busy_until,
                   failures=leaf.failures, last_error=state.last_error or leaf.last_error,
                   error_code=next((n.error_code for n in state.walk() if n.error_code is not None), None),
                   summary=" > ".join(f"{n.kind}:{n.phase}" for n in path),
                   claims=[] if state.finished else sorted(state.tree_claims()),
                   state=state.model_dump(mode="json") if include_state else None, **fields)


@dataclass(frozen=True)
class EventFilter:
    """Which events a subscriber wants; None: any. `actor_ids` also matches the actors they spawned (`parent_id`).
    `lagged` always passes."""
    kinds: frozenset[str] | None = None
    actor_ids: frozenset[str] | None = None
    types: frozenset[str] | None = None

    def matches(self, event: RuntimeEvent) -> bool:
        if event.type is EventType.LAGGED:
            return True
        return ((self.kinds is None or event.kind in self.kinds)
                and (self.actor_ids is None or event.actor_id in self.actor_ids or event.parent_id in self.actor_ids)
                and (self.types is None or event.type.value in self.types))


ANY = EventFilter()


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
