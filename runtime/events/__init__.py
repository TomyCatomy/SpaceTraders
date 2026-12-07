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
from runtime.events.bus import EventBus
from runtime.events.subscription import Subscription
from runtime.events.types import EventFilter, EventType, RuntimeEvent

__all__ = [
    "EventBus", "EventFilter", "EventType", "RuntimeEvent", "Subscription",
]
