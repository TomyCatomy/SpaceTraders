import asyncio
from enum import StrEnum
from typing import Literal

import pytest

from actors.navigate import NavigateState
from harness.crash import make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.leases import LeaseConflict, LeaseTable, ship_lease
from runtime.state import BaseState, Status, finished_children, finished_sub
from runtime.store import StateStore
from runtime.supervisor import Supervisor

S1, S2 = ship_lease("SHIP-1"), ship_lease("SHIP-2")


# --- LeaseTable on its own ---------------------------------------------------------------------------------------

def test_unrelated_actors_cannot_share_a_resource():
    table = LeaseTable()
    table.lease("a", None, {S1})
    with pytest.raises(LeaseConflict, match="held by actor a"):
        table.lease("b", None, {S1})
    table.lease("b", None, {S2})
    assert table.snapshot() == {S1: ["a"], S2: ["b"]}


def test_ancestor_lends_to_descendants_but_siblings_conflict():
    table = LeaseTable()
    table.lease("parent", None, {S1})
    table.lease("child", "parent", {S1})
    table.lease("grandchild", "child", {S1})
    with pytest.raises(LeaseConflict):
        table.lease("sibling", "parent", {S1})


def test_lease_many_is_all_or_nothing():
    table = LeaseTable()
    with pytest.raises(LeaseConflict):
        table.lease_many([("a", "p", {S1}), ("b", "p", {S2}), ("c", "p", {S1})])
    assert table.snapshot() == {}


def test_release_and_shrinking_claims_free_resources():
    table = LeaseTable()
    table.lease("a", None, {S1, S2})
    table.lease("a", None, {S2})
    table.lease("b", None, {S1})
    table.release("a")
    table.lease("c", None, {S2})


# --- test actors -------------------------------------------------------------------------------------------------

class HoldPhase(StrEnum):
    HOLD = "HOLD"


class HoldState(BaseState):
    """Claims a ship and never finishes."""
    kind: Literal["test_hold"] = "test_hold"
    phase: HoldPhase = HoldPhase.HOLD
    ship: str

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


async def hold(s: HoldState, ctx: StepContext) -> Outcome:
    await asyncio.Event().wait()


class Hold(Actor[HoldState]):
    State = HoldState
    steps = {HoldPhase.HOLD: hold}


class JobPhase(StrEnum):
    GO = "GO"
    BACK = "BACK"
    PARK = "PARK"


class JobState(BaseState):
    """Moves `ships` to `dest` via Spawn (or Call when there is one ship), then parks forever if `park`."""
    kind: Literal["test_job"] = "test_job"
    phase: JobPhase = JobPhase.GO
    ships: list[str]
    dest: str = "X1-TEST-B2"
    own_ship: str | None = None  # a ship this job claims itself
    park: bool = False

    def claims(self) -> set[str]:
        return {ship_lease(self.own_ship)} if self.own_ship else set()


async def job_go(s: JobState, ctx: StepContext) -> Outcome:
    orders = [NavigateState(ship=ship, dest=s.dest) for ship in s.ships]
    if len(orders) == 1:
        return Call(orders[0], then=JobPhase.BACK)
    return Spawn(orders, then=JobPhase.BACK)


async def job_back(s: JobState, ctx: StepContext) -> Outcome:
    if s.sub is not None:
        finished_sub(s, NavigateState)
    else:
        finished_children(s, NavigateState)
    return JobPhase.PARK if s.park else None


async def job_park(s: JobState, ctx: StepContext) -> Outcome:
    await asyncio.Event().wait()


class Job(Actor[JobState]):
    State = JobState
    steps = {JobPhase.GO: job_go, JobPhase.BACK: job_back, JobPhase.PARK: job_park}


def world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    server.add_ship("SHIP-2", "X1-TEST-A1")
    return server


async def settle():
    for _ in range(50):
        await asyncio.sleep(0)


# --- supervisor enforcement --------------------------------------------------------------------------------------

async def test_add_refuses_a_second_actor_for_the_same_ship_until_the_first_finishes():
    server, store = world(), StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        first = NavigateState(ship="SHIP-1", dest="X1-TEST-B2")
        supervisor.add(first)
        second = NavigateState(ship="SHIP-1", dest="X1-TEST-A1")
        with pytest.raises(LeaseConflict):
            supervisor.add(second)
        assert store.get(second.actor_id) is None
        await supervisor.wait(first.actor_id)
        supervisor.add(second)  # released when the first finished
        assert (await supervisor.wait(second.actor_id)).status is Status.DONE


async def test_spawning_two_children_for_one_ship_fails_before_any_request():
    server, store = world(), StateStore.in_memory()
    final, calls = await run_actor(server, store, JobState(ships=["SHIP-1", "SHIP-1"]))
    assert final.status is Status.FAILED and "LeaseConflict" in final.last_error
    assert calls == 0 and store.children_of(final.actor_id) == []


async def test_parent_lends_its_own_ship_to_a_spawned_child():
    server, store = world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, JobState(ships=["SHIP-1", "SHIP-2"], own_ship="SHIP-1"))
    assert final.status is Status.DONE


async def test_call_for_a_ship_held_elsewhere_fails_before_any_request():
    server, store = world(), StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        supervisor.add(HoldState(ship="SHIP-1"))
        job = JobState(ships=["SHIP-1"])
        supervisor.add(job)
        final = await supervisor.wait(job.actor_id)
    assert final.status is Status.FAILED and "LeaseConflict" in final.last_error
    assert final.sub is None  # the step that called the sub-actor was discarded
    assert server.calls == []


async def test_a_called_sub_actor_releases_its_ship_when_it_finishes():
    server, store = world(), StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        job = JobState(ships=["SHIP-1"], park=True)
        supervisor.add(job)
        await settle()
        assert supervisor.snapshot()[0]["phase"] == "PARK"
        assert supervisor.leases.snapshot() == {}
        supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-A1"))


async def test_resume_rebuilds_leases_and_remove_releases_them():
    server, store = world(), StateStore.in_memory()
    held = HoldState(ship="SHIP-1")
    store.save(held)
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        assert supervisor.resume_all() == 1
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-B2"))
        await supervisor.remove(held.actor_id)
        supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-B2"))


async def test_resume_fails_an_actor_whose_lease_conflicts():
    store = StateStore.in_memory()
    a, b = HoldState(ship="SHIP-1"), HoldState(ship="SHIP-1")  # only possible by editing the database by hand
    store.save_many([a, b])
    server = world()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        assert supervisor.resume_all() == 1
    statuses = sorted(s.status for s in store.load())
    assert statuses == [Status.FAILED, Status.RUNNING]


async def test_resume_leases_ancestors_before_the_descendants_they_lend_to():
    store = StateStore.in_memory()
    top = HoldState(ship="SHIP-1")
    middle = HoldState(ship="SHIP-1", parent_id=top.actor_id)
    leaf = HoldState(ship="SHIP-1", parent_id=middle.actor_id)
    for state in (leaf, top, middle):  # loaded in that order: the middle one last
        store.save(state)
    server = world()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        assert supervisor.resume_all() == 3
        assert sorted(supervisor.leases.snapshot()[S1]) == sorted([top.actor_id, middle.actor_id, leaf.actor_id])
    assert all(s.status is Status.RUNNING for s in store.load())


class WatchPhase(StrEnum):
    SPAWN = "SPAWN"
    WATCH = "WATCH"


class WatchState(BaseState):
    """Spawns a never-ending HoldState per ship and waits for any of them."""
    kind: Literal["test_watch"] = "test_watch"
    phase: WatchPhase = WatchPhase.SPAWN
    ships: list[str]


async def watch_spawn(s: WatchState, ctx: StepContext) -> Outcome:
    return Spawn([HoldState(ship=ship) for ship in s.ships], then=WatchPhase.WATCH, wait="any")


async def watch_any(s: WatchState, ctx: StepContext) -> Outcome:
    return WatchPhase.WATCH


class Watch(Actor[WatchState]):
    State = WatchState
    steps = {WatchPhase.SPAWN: watch_spawn, WatchPhase.WATCH: watch_any}


async def test_stop_does_not_restart_children_whose_tasks_it_cancelled():
    server, store = world(), StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        parent = WatchState(ships=["SHIP-1", "SHIP-2"])
        supervisor.add(parent)
        await settle()
        children = store.children_of(parent.actor_id)
        assert len(supervisor.running()) == 3
        stopping = asyncio.ensure_future(supervisor.stop())
        while any(supervisor.is_running(c) for c in children):  # cancelled, as stop goes on
            await asyncio.sleep(0)
        await asyncio.wait_for(supervisor.wait_any(children), 1)  # what the parent does on seeing them end
        await stopping
        assert supervisor.running() == []
    assert not [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
