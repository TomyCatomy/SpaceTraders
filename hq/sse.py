"""The Server-Sent Events stream of `GET /events`: which events a client asked for, and the messages it gets."""
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Query

from hq.schemas import ActorView, EventsSnapshot
from runtime.control import DispatcherControl
from runtime.events import EventBus, EventFilter, EventType, RuntimeEvent


@dataclass
class EventQuery:
    """The query parameters of `GET /events`. Filters apply to events and snapshots alike."""
    kind: Annotated[list[str] | None, Query(description="actor kinds (repeatable)")] = None
    actor_id: Annotated[list[str] | None, Query(description="actors, with the actors they spawned (repeatable)")] = None
    type: Annotated[list[str] | None, Query(description="event types, e.g. actor.finished")] = None
    include_state: bool = False
    snapshot: bool = True

    def event_filter(self) -> EventFilter:
        return EventFilter(kinds=_frozen(self.kind), actor_ids=_frozen(self.actor_id), types=_frozen(self.type))

    def shows(self, actor: dict[str, Any]) -> bool:
        """Whether a running actor (as `Dispatcher.actors()` lists it) belongs in a snapshot."""
        ids = self.actor_id
        return ((not self.kind or actor["kind"] in self.kind)
                and (not ids or actor["actor_id"] in ids or actor.get("parent_id") in ids))


def _frozen(values: list[str] | None) -> frozenset[str] | None:
    return frozenset(values) if values else None


class SseStream:
    """One client's stream: what it missed or a snapshot first, then live events with heartbeats."""

    def __init__(self, bus: EventBus, dispatcher: DispatcherControl, query: EventQuery, queue_size: int,
                 heartbeat_seconds: float):
        self._bus, self._dispatcher, self._query = bus, dispatcher, query
        self._filter = query.event_filter()
        self._queue_size, self._heartbeat = queue_size, heartbeat_seconds

    async def messages(self, last_event_id: str | None) -> AsyncIterator[str]:
        sub = self._bus.subscribe(self._filter, max_queued=self._queue_size, include_state=self._query.include_state)
        try:
            for message in self._opening(last_event_id):
                yield message
            async for message in self._live(sub):
                yield message
        finally:
            sub.close()

    def _opening(self, last_event_id: str | None) -> list[str]:
        missed = _missed_events(self._bus, last_event_id)
        if missed is not None:
            return [self._event_message(event) for event in missed if self._filter.matches(event)]
        if self._query.snapshot:
            return [self._snapshot_message()]
        if last_event_id:  # cannot catch up and no snapshot wanted: tell the client to resync
            return [self._event_message(RuntimeEvent(type=EventType.LAGGED, seq=self._bus.seq, at=self._bus.now(),
                                                     detail={"dropped": None, "reason": "Last-Event-ID not found"}))]
        return []

    async def _live(self, sub) -> AsyncIterator[str]:
        while True:
            try:
                event = await asyncio.wait_for(sub.get(), self._heartbeat)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if event is None:  # the bus closed: shutting down
                return
            for message in self._messages_for(event):
                yield message

    def _messages_for(self, event: RuntimeEvent) -> list[str]:
        """The event; after a `lagged` event, a fresh snapshot too (if snapshots are wanted)."""
        resync = event.type is EventType.LAGGED and self._query.snapshot
        return [self._event_message(event)] + ([self._snapshot_message()] if resync else [])

    def _snapshot_message(self) -> str:
        bus = self._bus
        states = [actor for actor in self._dispatcher.actors() if self._query.shows(actor)]
        body = EventsSnapshot(seq=bus.seq, actors=[ActorView.from_state(actor) for actor in states])
        return sse_message("snapshot", body.model_dump_json(), f"{bus.epoch}-{bus.seq}")

    def _event_message(self, event: RuntimeEvent) -> str:
        data = event.model_dump_json(exclude=None if self._query.include_state else {"state"})
        return sse_message(event.type.value, data, f"{self._bus.epoch}-{event.seq}")


def sse_message(event: str, data: str, id: str | None = None) -> str:
    """One Server-Sent Events message."""
    lines = ([f"id: {id}"] if id else []) + [f"event: {event}"] + [f"data: {line}" for line in data.split("\n")]
    return "\n".join(lines) + "\n\n"


def _missed_events(bus: EventBus, last_event_id: str | None) -> list[RuntimeEvent] | None:
    """The events after a `Last-Event-ID` (`<epoch>-<seq>`), or None if there is none or it cannot be served (other
    epoch, i.e. another process; malformed; older than the bus's history)."""
    if not last_event_id:
        return None
    epoch, _, seq = last_event_id.strip().rpartition("-")
    if epoch != bus.epoch or not seq.isdigit():
        return None
    return bus.since(int(seq))
