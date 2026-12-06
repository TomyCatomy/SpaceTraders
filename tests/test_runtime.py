from enum import StrEnum
from typing import Literal

import pytest

from actors.navigate import NavigatePhase, NavigateState
from client.scheduler import ApiScheduler
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import BaseState, Status, finished_sub, state_from_json
from runtime.store import StateStore
from runtime.supervisor import Supervisor

# --- a composite test actor: visit waypoints in order, reusing NavigateTo for every hop ------------------------

class TourPhase(StrEnum):
    NEXT = "NEXT"
    ARRIVED = "ARRIVED"


class TourState(BaseState):
    kind: Literal["test_tour"] = "test_tour"
    phase: TourPhase = TourPhase.NEXT
    ship: str
    route: list[str]
    index: int = 0
    visited: list[str] = []


async def tour_next(s: TourState, ctx: StepContext) -> Outcome:
    if s.index >= len(s.route):
        return None
    return Call(NavigateState(ship=s.ship, dest=s.route[s.index], refuel=True), then=TourPhase.ARRIVED)


async def tour_arrived(s: TourState, ctx: StepContext) -> Outcome:
    hop = finished_sub(s, NavigateState)
    s.visited.append(hop.location)
    s.index += 1
    return TourPhase.NEXT


class Tour(Actor[TourState]):
    State = TourState
    steps = {TourPhase.NEXT: tour_next, TourPhase.ARRIVED: tour_arrived}


def tour_world(fuel: int = 400) -> FakeServer:
    server = FakeServer()
    for symbol, x, y in [("X1-TEST-A1", 0, 0), ("X1-TEST-B2", 30, 40), ("X1-TEST-C3", 60, 80),
                         ("X1-TEST-FAR", 3000, 4000)]:
        server.add_waypoint(symbol, x, y)
    server.add_ship("SHIP-1", "X1-TEST-A1", fuel=fuel)
    return server


ROUTE = ["X1-TEST-B2", "X1-TEST-C3", "X1-TEST-A1"]


async def test_call_runs_sub_actor_and_resumes_parent():
    server = tour_world()
    final, _ = await run_actor(server, StateStore.in_memory(), TourState(ship="SHIP-1", route=ROUTE))
    assert final.status is Status.DONE
    assert final.visited == ROUTE
    assert final.sub is None
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-A1", 400)


async def test_composite_actor_is_crash_safe():
    report = await assert_crash_safe(tour_world, lambda: TourState(ship="SHIP-1", route=ROUTE))
    assert report.reference_calls == 3 * 4


async def test_child_failure_fails_parent():
    server = tour_world(fuel=10)
    final, _ = await run_actor(server, StateStore.in_memory(), TourState(ship="SHIP-1", route=["X1-TEST-FAR"]))
    assert final.status is Status.FAILED
    assert final.sub.status is Status.FAILED
    assert "navigate failed" in final.last_error


async def test_nested_state_round_trips_through_store():
    store = StateStore.in_memory()
    state = TourState(ship="S", route=ROUTE, sub=NavigateState(ship="S", dest="X1-TEST-B2"), resume="ARRIVED")
    store.save(state)
    loaded = store.get(state.actor_id)
    assert isinstance(loaded, TourState) and isinstance(loaded.sub, NavigateState)
    assert loaded == state
    assert state_from_json(state.model_dump_json()) == state
    assert [s.actor_id for s in store.load(Status.RUNNING)] == [state.actor_id]
    store.delete(state.actor_id)
    assert store.get(state.actor_id) is None


# --- runner guarantees ---------------------------------------------------------------------------------------

class FlakyPhase(StrEnum):
    WORK = "WORK"


class FlakyState(BaseState):
    kind: Literal["test_flaky"] = "test_flaky"
    phase: FlakyPhase = FlakyPhase.WORK
    items: list[int] = [1, 2, 3]
    fail_times: int = 1


_attempts_seen: list[list[int]] = []


async def flaky_work(s: FlakyState, ctx: StepContext) -> Outcome:
    s.items.pop()  # mutate, then fail: the mutation must not survive
    _attempts_seen.append(list(s.items))
    if len(_attempts_seen) <= s.fail_times:
        raise RuntimeError("boom")
    return None


class Flaky(Actor[FlakyState]):
    State = FlakyState
    steps = {FlakyPhase.WORK: flaky_work}


async def test_failed_step_changes_are_rolled_back():
    _attempts_seen.clear()
    final, _ = await run_actor(FakeServer(), StateStore.in_memory(), FlakyState())
    assert final.status is Status.DONE
    assert _attempts_seen == [[1, 2], [1, 2]]  # the retry saw the original list again
    assert final.items == [1, 2]
    assert final.failures == 0 and final.last_error is None


async def test_failed_node_records_why_it_failed():
    _attempts_seen.clear()
    final, _ = await run_actor(FakeServer(), StateStore.in_memory(), FlakyState(fail_times=99, items=list(range(9))))
    assert final.status is Status.FAILED and final.failures == Flaky.max_failures
    assert final.error_code is None and not final.failed_permanently  # retries exhausted, not an API error code


async def test_steps_must_cover_every_phase():
    with pytest.raises(TypeError, match="missing"):
        class Incomplete(Actor[TourState]):
            State = TourState
            steps = {TourPhase.NEXT: tour_next}


async def test_duplicate_state_kind_rejected():
    with pytest.raises(TypeError, match="already used"):
        class Impostor(BaseState):
            kind: Literal["navigate"] = "navigate"
            phase: TourPhase = TourPhase.NEXT


# --- supervisor ----------------------------------------------------------------------------------------------

async def test_supervisor_runs_actors_through_scheduler_and_resumes_after_restart():
    server = tour_world()
    server.add_ship("SHIP-2", "X1-TEST-A1")
    store = StateStore.in_memory()
    async with ApiScheduler(clock=server.clock) as scheduler:
        ctx = StepContext(make_api(server.transport(), scheduler), server.clock)

        async with Supervisor(ctx, store) as supervisor:
            first = NavigateState(ship="SHIP-1", dest="X1-TEST-B2")
            supervisor.add(first)
            assert (await supervisor.wait(first.actor_id)).status is Status.DONE

        # A previous process stored SHIP-2's actor mid-trip and died; a new supervisor picks it up.
        stored = NavigateState(ship="SHIP-2", dest="X1-TEST-C3", phase=NavigatePhase.ARRIVE)
        store.save(stored)
        async with Supervisor(ctx, store) as supervisor:
            assert supervisor.resume_all() == 1
            snapshot = supervisor.snapshot()
            assert [s["actor_id"] for s in snapshot] == [stored.actor_id]
            assert (await supervisor.wait(stored.actor_id)).status is Status.DONE
        assert scheduler.stats().sent == len(server.calls)
    assert server.snapshot()["ships"]["SHIP-2"][:2] == ("DOCKED", "X1-TEST-C3")
