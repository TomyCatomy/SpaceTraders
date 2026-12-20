"""Stalled actors: progress stamps (runtime/state/progress.py), the view (runtime/stalled.py), free ships."""
from datetime import UTC, datetime, timedelta

from support.control import supervisor_for, world
from support.stalled import AdvanceState, LoopState, until_parked

from actors.stay import StayState
from runtime.clock import FakeClock
from runtime.control import SupervisorControl
from runtime.leases import LeaseTable, ship_lease
from runtime.stalled import stalled_actors
from runtime.state.progress import RECENT_MARKERS, note_step, start_progress
from runtime.store import StateStore

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def minutes(n: float) -> datetime:
    return T0 + timedelta(minutes=n)


async def test_a_looping_actor_is_stalled_and_an_advancing_or_paused_one_is_not():
    server = world()
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        loop, advance, paused = LoopState(), AdvanceState(), LoopState()
        for state in (loop, advance, paused):
            supervisor.add(state)
        await until_parked(supervisor, [loop.actor_id, advance.actor_id, paused.actor_id])
        await supervisor.pause(paused.actor_id)
        view = SupervisorControl(supervisor).stalled(20)
    assert server.clock.now() - T0 >= timedelta(minutes=39)
    assert [a["actor_id"] for a in view["actors"]] == [loop.actor_id]
    entry = view["actors"][0]
    assert entry["kind"] == "test_stall_loop" and entry["idle_steps"] >= 38
    assert entry["since"] == T0.isoformat() and "waiting for a price" in entry["reason"]


async def test_one_phase_repeated_counts_from_the_threshold():
    server = world()
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        loop = LoopState(rounds=10, alternate=False)
        supervisor.add(loop)
        await until_parked(supervisor, [loop.actor_id])
        control = SupervisorControl(supervisor)
        assert control.stalled(20)["actors"] == []
        assert [a["actor_id"] for a in control.stalled(5)["actors"]] == [loop.actor_id]


def test_a_cycle_of_known_markers_is_no_progress_and_a_new_one_is():
    state = LoopState()
    start_progress(state, T0)
    state.phase = state.phase_type()("CHECK")
    note_step(state, minutes(1))
    assert state.progress_at == minutes(1) and state.idle_steps == 0  # a state not seen before
    state.phase, state.polls, state.busy_until = state.phase_type()("WAIT"), 7, minutes(9)
    note_step(state, minutes(2))
    assert state.progress_at == minutes(1) and state.idle_steps == 1  # back to the first one: a cycle
    state.rounds = 3
    note_step(state, minutes(3))
    assert state.progress_at == minutes(3) and state.idle_steps == 0
    assert len(state.progress_seen) <= RECENT_MARKERS


def _stamped(state, at: float, idle: int):
    state.progress_at, state.idle_steps = minutes(at), idle
    return state


def test_a_parent_is_not_stalled_while_a_child_gets_on():
    parent = _stamped(LoopState(), 0, 5)
    child = _stamped(LoopState(parent_id=parent.actor_id, ship="SHIP-1"), 50, 0)
    assert stalled_actors([parent, child], minutes(60), timedelta(minutes=20)) == []


def test_a_stalled_family_is_listed_once_at_the_top():
    parent = _stamped(LoopState(), 0, 5)
    child = _stamped(LoopState(parent_id=parent.actor_id, ship="SHIP-1"), 10, 3)
    entries = stalled_actors([parent, child], minutes(60), timedelta(minutes=20))
    assert [e["actor_id"] for e in entries] == [parent.actor_id]
    assert entries[0]["stalled_children"] == [child.actor_id] and entries[0]["since"] == minutes(10).isoformat()


def test_a_long_wait_without_idle_steps_is_not_stalled():
    waiting = _stamped(LoopState(), 0, 0)
    assert stalled_actors([waiting], minutes(120), timedelta(minutes=20)) == []


def test_lease_table_knows_since_when_a_ship_is_free():
    clock = FakeClock(T0)
    table = LeaseTable(clock=clock)
    assert table.free_since(ship_lease("S1")) == T0
    table.lease("a", None, {ship_lease("S1")})
    assert table.free_since(ship_lease("S1")) is None
    clock.advance(600)
    table.lease("a", None, set())
    assert table.free_since(ship_lease("S1")) == minutes(10)
    table.lease("b", None, {ship_lease("S1")})
    clock.advance(60)
    table.release("b")
    assert table.free_since(ship_lease("S1")) == minutes(11)


async def test_a_stay_actor_parked_for_hours_is_parked_not_stalled():
    server = world()
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        stay, loop = StayState(ship="SHIP-1", at="X1-TEST-B2"), LoopState(ship="SHIP-2")
        supervisor.add(stay)
        supervisor.add(loop)
        await until_parked(supervisor, [stay.actor_id, loop.actor_id])
        for _ in range(3):  # nudged: a cycle of known states, so idle steps
            supervisor.nudge(stay.actor_id)
            await until_parked(supervisor, [stay.actor_id])
        server.clock.advance(3 * 3600)
        view = SupervisorControl(supervisor).stalled(20)
    assert [a["actor_id"] for a in view["actors"]] == [loop.actor_id]
    assert [(a["actor_id"], a["ships"]) for a in view["parked"]] == [(stay.actor_id, ["SHIP-1"])]
    assert "kept at X1-TEST-B2" in view["parked"][0]["reason"]


def test_a_stand_by_ship_ready_and_waiting_is_parked_not_stalled():
    from actors.extraction.stand import SiteRole, SiteStandState
    from actors.multi_step.stand_state import StandPhase
    from runtime.stalled import parked_actors
    stand = SiteStandState(ship="ST1", at="X1-A-B", role=SiteRole.STORE, phase=StandPhase.WAIT, ready=True)
    start_progress(stand, minutes(0))
    stand.idle_steps = 161
    assert stalled_actors([stand], minutes(300), timedelta(minutes=20)) == []
    [entry] = parked_actors([stand])
    assert entry["actor_id"] == stand.actor_id and "standing by" in entry["reason"]
