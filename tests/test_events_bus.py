"""EventBus: ordering, filters, lagging subscribers, history, closing."""
import asyncio
from datetime import UTC, datetime

from support.events import drain

from runtime.clock import FakeClock
from runtime.events import EventBus, EventFilter, EventType, RuntimeEvent

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def event(kind: str = "travel", actor_id: str = "a1", type: EventType = EventType.STEP, **fields) -> RuntimeEvent:
    return RuntimeEvent(type=type, at=T0, kind=kind, actor_id=actor_id, **fields)


async def test_events_are_numbered_and_delivered_in_order():
    bus = EventBus(clock=FakeClock())
    first, second = bus.subscribe(), bus.subscribe()
    for n in range(3):
        bus.publish(event(phase=str(n)))
    assert bus.seq == 3
    for sub in (first, second):
        assert [(e.seq, e.phase) for e in drain(sub)] == [(1, "0"), (2, "1"), (3, "2")]
    late = bus.subscribe()  # gets only what is published from now on
    bus.publish(event(phase="3"))
    assert [e.seq for e in drain(late)] == [4]


async def test_filters_by_kind_actor_and_type():
    bus = EventBus()
    by_kind = bus.subscribe(EventFilter(kinds=frozenset({"trade"})))
    by_actor = bus.subscribe(EventFilter(actor_ids=frozenset({"p"})))
    by_type = bus.subscribe(EventFilter(types=frozenset({"actor.finished"})))
    bus.publish(event("travel", "p"))
    bus.publish(event("trade", "c", parent_id="p"))  # spawned by p: matches p's filter
    bus.publish(event("trade", "x", type=EventType.FINISHED))
    assert [e.actor_id for e in drain(by_kind)] == ["c", "x"]
    assert [e.actor_id for e in drain(by_actor)] == ["p", "c"]
    assert [e.actor_id for e in drain(by_type)] == ["x"]


async def test_a_slow_subscriber_lags_without_blocking_anyone():
    bus = EventBus(max_queued=100)
    slow = bus.subscribe(max_queued=2)
    fast = bus.subscribe()
    for n in range(5):
        bus.publish(event(phase=str(n)))  # never blocks
    assert len(drain(fast)) == 5
    got = drain(slow)
    assert [e.type for e in got] == [EventType.STEP, EventType.STEP, EventType.LAGGED]
    assert [e.seq for e in got[:2]] == [1, 2] and got[2].detail == {"dropped": 3} and got[2].seq == 5
    assert slow.dropped == 3
    bus.publish(event(phase="new"))  # after the lagged notice, delivery resumes
    assert [e.phase for e in drain(slow)] == ["new"]


async def test_nothing_is_queued_after_an_overflow_until_lagged_is_read():
    """Order stays: older events, lagged, newer ones; even if the queue has room again meanwhile."""
    bus = EventBus()
    sub = bus.subscribe(max_queued=1)
    bus.publish(event(phase="kept"))
    bus.publish(event(phase="dropped"))
    assert sub.get_nowait().phase == "kept"
    bus.publish(event(phase="also dropped"))  # there is room now, but the lag notice comes first
    lagged = sub.get_nowait()
    assert lagged.type is EventType.LAGGED and lagged.detail == {"dropped": 2}
    bus.publish(event(phase="next"))
    assert [e.phase for e in drain(sub)] == ["next"]


async def test_get_waits_and_unsubscribe_ends_it():
    bus = EventBus()
    sub = bus.subscribe()
    reader = asyncio.create_task(sub.get())
    await asyncio.sleep(0)
    bus.publish(event())
    assert (await reader).seq == 1
    reader = asyncio.create_task(sub.get())
    await asyncio.sleep(0)
    sub.close()
    assert await reader is None and bus.subscribers == 0
    bus.publish(event())
    assert sub.get_nowait() is None  # no longer delivered
    sub.close()  # idempotent


async def test_close_delivers_queued_events_then_ends_iteration():
    bus = EventBus()
    with bus.subscribe() as sub:
        bus.publish(event(phase="last"))
        bus.close()
        assert [e.phase async for e in sub] == ["last"]
    assert bus.subscribe().closed  # later subscriptions start closed
    assert bus.subscribers == 0


async def test_history_serves_reconnects_until_it_runs_out():
    bus = EventBus(history=3)
    assert bus.since(0) == []
    for _ in range(5):
        bus.publish(event())
    assert [e.seq for e in bus.since(3)] == [4, 5]
    assert [e.seq for e in bus.since(2)] == [3, 4, 5]
    assert bus.since(1) is None  # event 2 is no longer kept
    assert bus.since(5) == [] and bus.since(6) is None  # from the future: another bus
    assert EventBus().epoch != bus.epoch


async def test_wants_state_follows_the_subscribers():
    bus = EventBus()
    plain = bus.subscribe()
    assert not bus.wants_state
    with bus.subscribe(include_state=True):
        assert bus.wants_state
    assert not bus.wants_state
    plain.close()
