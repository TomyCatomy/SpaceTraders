"""The event bus (runtime/events.py) and what the Supervisor and runner publish on it."""
import asyncio
from datetime import UTC, datetime
from enum import StrEnum
from typing import Literal

import httpx
from test_dispatcher import FAR, STATION_B, policy, settle, wait_for, world

from actors.dispatcher import Dispatcher
from harness.crash import make_api
from runtime.actor import Actor, Outcome, StepContext
from runtime.clock import FakeClock
from runtime.events import EventBus, EventFilter, EventType, RuntimeEvent
from runtime.leases import ship_lease
from runtime.state import BaseState, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def event(kind: str = "travel", actor_id: str = "a1", type: EventType = EventType.STEP, **fields) -> RuntimeEvent:
    return RuntimeEvent(type=type, at=T0, kind=kind, actor_id=actor_id, **fields)


def drain(sub) -> list[RuntimeEvent]:
    out = []
    while (e := sub.get_nowait()) is not None:
        out.append(e)
    return out


# --- the bus ---------------------------------------------------------------------------------------------------------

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


# --- what the runtime publishes --------------------------------------------------------------------------------------

class CountPhase(StrEnum):
    ONE = "ONE"
    TWO = "TWO"


class CountState(BaseState):
    kind: Literal["test_events_count"] = "test_events_count"
    phase: CountPhase = CountPhase.ONE
    ship: str | None = None
    fail_with: int | None = None  # API error code the second step fails with (permanently)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship else set()


async def count_one(s: CountState, ctx: StepContext) -> Outcome:
    return CountPhase.TWO


async def count_two(s: CountState, ctx: StepContext) -> Outcome:
    if s.fail_with is not None:
        request = httpx.Request("POST", "http://test/my/ships/X/navigate")
        response = httpx.Response(400, json={"error": {"code": s.fail_with, "message": "no"}}, request=request)
        raise httpx.HTTPStatusError("400 Bad Request", request=request, response=response)
    return None


class Count(Actor[CountState]):
    State = CountState
    steps = {CountPhase.ONE: count_one, CountPhase.TWO: count_two}
    is_permanent = staticmethod(lambda error: True)


class ParkPhase(StrEnum):
    PARK = "PARK"
    END = "END"


class ParkState(BaseState):
    kind: Literal["test_events_park"] = "test_events_park"
    phase: ParkPhase = ParkPhase.PARK
    note: str = ""


async def park(s: ParkState, ctx: StepContext) -> Outcome:
    s.awaiting_nudge = True
    return ParkPhase.END


async def park_end(s: ParkState, ctx: StepContext) -> Outcome:
    return None


class Park(Actor[ParkState]):
    State = ParkState
    steps = {ParkPhase.PARK: park, ParkPhase.END: park_end}


def bare_supervisor(store: StateStore | None = None) -> Supervisor:
    server = world(ships=1)
    return Supervisor(StepContext(make_api(server.transport()), server.clock), store or StateStore.in_memory())


async def test_runner_publishes_start_steps_and_finish():
    async with bare_supervisor() as supervisor:
        sub = supervisor.events.subscribe()
        state = CountState(ship="SHIP-1")
        supervisor.add(state)
        await supervisor.wait(state.actor_id)
        events = drain(sub)
    assert [(e.type, e.phase, e.status) for e in events] == [
        (EventType.STARTED, "ONE", "RUNNING"),
        (EventType.STEP, "TWO", "RUNNING"),
        (EventType.STEP, "TWO", "DONE"),
        (EventType.FINISHED, "TWO", "DONE"),
    ]
    started, step = events[0], events[1]
    assert not started.resumed and started.claims == ["ship:SHIP-1"] and events[-1].claims == []
    assert step.actor_id == state.actor_id and step.kind == "test_events_count" and step.parent_id is None
    assert step.summary == "test_events_count:TWO" and step.state is None
    assert [e.seq for e in events] == sorted(e.seq for e in events)


async def test_failure_is_reported_with_error_and_code():
    async with bare_supervisor() as supervisor:
        sub = supervisor.events.subscribe(EventFilter(types=frozenset({"actor.finished"})))
        state = CountState(fail_with=4214)
        supervisor.add(state)
        await supervisor.wait(state.actor_id)
        [finished] = drain(sub)
    assert finished.status == "FAILED" and finished.error_code == 4214 and finished.failures == 1
    assert "HTTPStatusError (error code 4214)" in finished.last_error


async def test_whole_state_only_when_a_subscriber_asks():
    async with bare_supervisor() as supervisor:
        with supervisor.events.subscribe(include_state=True) as sub:
            state = CountState()
            supervisor.add(state)
            await supervisor.wait(state.actor_id)
            events = drain(sub)
    assert all(e.state is not None and e.state["actor_id"] == state.actor_id for e in events)
    assert events[-1].state["status"] == "DONE"


async def test_pause_update_resume_and_cancel_are_published():
    async with bare_supervisor() as supervisor:
        sub = supervisor.events.subscribe()
        state = ParkState()
        supervisor.add(state)
        await wait_for(lambda: supervisor.is_parked(state.actor_id))
        await supervisor.pause(state.actor_id)
        await supervisor.update(state.actor_id, lambda s: setattr(s, "note", "hi"))
        await supervisor.resume(state.actor_id)  # it reconciles, then finishes
        await supervisor.wait(state.actor_id)
        events = drain(sub)

        other = ParkState()
        supervisor.add(other)
        await wait_for(lambda: supervisor.is_parked(other.actor_id))
        await supervisor.cancel(other.actor_id)
        cancelled = drain(sub)
    assert [(e.type, e.paused) for e in events] == [
        (EventType.STARTED, False),
        (EventType.STEP, False),  # PARK -> END, parked
        (EventType.PAUSED, True),
        (EventType.UPDATED, True),
        (EventType.RESUMED, False),
        (EventType.STEP, False),  # reconcile
        (EventType.STEP, False),  # END -> DONE
        (EventType.FINISHED, False),
    ]
    assert events[2].waiting_for == "paused" and events[3].state is None
    assert [(e.type, e.status) for e in cancelled][-2:] == [(EventType.CANCELLED, "CANCELLED"),
                                                             (EventType.FINISHED, "CANCELLED")]
    assert cancelled[-1].last_error == "cancelled"


async def test_cancelling_a_stored_actor_without_a_task_is_published():
    store = StateStore.in_memory()
    state = CountState()
    store.save(state)  # e.g. not resumed yet
    async with bare_supervisor(store) as supervisor:
        sub = supervisor.events.subscribe()
        await supervisor.cancel(state.actor_id)
        assert [(e.type, e.status) for e in drain(sub)] == [(EventType.CANCELLED, "CANCELLED"),
                                                             (EventType.FINISHED, "CANCELLED")]


async def test_resumed_actors_say_so():
    store = StateStore.in_memory()
    store.save(CountState())
    async with bare_supervisor(store) as supervisor:
        sub = supervisor.events.subscribe(EventFilter(types=frozenset({"actor.started"})))
        assert supervisor.resume_all() == 1
        [started] = drain(sub)
        assert started.resumed


async def test_finish_listeners_can_be_removed():
    seen = []
    async with bare_supervisor() as supervisor:
        supervisor.add_finish_listener(seen.append)
        first = CountState()
        supervisor.add(first)
        await supervisor.wait(first.actor_id)
        supervisor.remove_finish_listener(seen.append)
        supervisor.remove_finish_listener(seen.append)  # no-op
        second = CountState()
        supervisor.add(second)
        await supervisor.wait(second.actor_id)
    assert [s.actor_id for s in seen] == [first.actor_id]


async def test_a_broken_bus_does_not_break_actors(monkeypatch):
    async with bare_supervisor() as supervisor:
        def explode(event):
            raise RuntimeError("bus down")
        monkeypatch.setattr(supervisor.events, "publish", explode)
        state = CountState()
        supervisor.add(state)
        assert (await supervisor.wait(state.actor_id)).status is Status.DONE


# --- dispatcher events -----------------------------------------------------------------------------------------------

async def test_dispatcher_publishes_job_starts_and_backoffs():
    server = world(ships=1)
    async with Supervisor(StepContext(make_api(server.transport()), server.clock),
                          StateStore.in_memory()) as supervisor:
        sub = supervisor.events.subscribe(EventFilter(kinds=frozenset({"dispatcher"})))
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        [job_started] = [e for e in drain(sub) if e.type is EventType.JOB_STARTED]
        assert job_started.actor_id == dispatcher.actor_id and job_started.detail["ship"] == "SHIP-1"
        assert job_started.detail["job"] == "station" and job_started.detail["job_kind"] == "travel"

    server = world(ships=1)
    server.ships["SHIP-1"].fuel = 10  # FAR is out of reach: the job fails
    async with Supervisor(StepContext(make_api(server.transport()), server.clock),
                          StateStore.in_memory()) as supervisor:
        sub = supervisor.events.subscribe(EventFilter(types=frozenset({"dispatcher.ship_backoff"})))
        dispatcher = Dispatcher(supervisor, policy({"job": "station", "params": {"waypoint": FAR}}))
        await dispatcher.start()
        await wait_for(lambda: supervisor.get(dispatcher.actor_id).job_failures)
        [backoff] = drain(sub)
        assert backoff.detail["ship"] == "SHIP-1" and backoff.detail["failures"] == 1
        assert "NoRouteError" in backoff.detail["outcome"] and backoff.detail["retry_after"]
