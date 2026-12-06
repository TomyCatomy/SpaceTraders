import asyncio
from enum import StrEnum
from typing import Literal

from actors.navigate import NavigateState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import Actor, ActorRunner, Call, Outcome, Spawn, StepContext
from runtime.state import BaseState, Status, finished_children, finished_sub
from runtime.store import StateStore
from runtime.supervisor import Supervisor

# --- a coordinator that sends several ships to waypoints in parallel ---------------------------------------------


class FleetPhase(StrEnum):
    SEND = "SEND"
    COLLECT = "COLLECT"


class FleetState(BaseState):
    kind: Literal["test_fleet"] = "test_fleet"
    phase: FleetPhase = FleetPhase.SEND
    orders: dict[str, str]  # ship -> destination
    arrived: dict[str, str] = {}


async def fleet_send(s: FleetState, ctx: StepContext) -> Outcome:
    return Spawn([NavigateState(ship=ship, dest=dest) for ship, dest in s.orders.items()], then=FleetPhase.COLLECT)


async def fleet_collect(s: FleetState, ctx: StepContext) -> Outcome:
    for hop in finished_children(s, NavigateState):
        s.arrived[hop.ship] = hop.location
    return None


class Fleet(Actor[FleetState]):
    State = FleetState
    steps = {FleetPhase.SEND: fleet_send, FleetPhase.COLLECT: fleet_collect}


# --- a wrapper that Calls the coordinator, so the Spawn happens inside a sub-actor ------------------------------


class WrapPhase(StrEnum):
    START = "START"
    END = "END"


class WrapState(BaseState):
    kind: Literal["test_wrap"] = "test_wrap"
    phase: WrapPhase = WrapPhase.START
    orders: dict[str, str]
    result: dict[str, str] = {}


async def wrap_start(s: WrapState, ctx: StepContext) -> Outcome:
    return Call(FleetState(orders=s.orders), then=WrapPhase.END)


async def wrap_end(s: WrapState, ctx: StepContext) -> Outcome:
    s.result = finished_sub(s, FleetState).arrived
    return None


class Wrap(Actor[WrapState]):
    State = WrapState
    steps = {WrapPhase.START: wrap_start, WrapPhase.END: wrap_end}


ORDERS = {"SHIP-1": "X1-TEST-B2", "SHIP-2": "X1-TEST-C3"}


def world(fuel: int = 400) -> FakeServer:
    server = FakeServer()
    for symbol, x, y in [("X1-TEST-A1", 0, 0), ("X1-TEST-B2", 30, 40), ("X1-TEST-C3", 60, 80),
                         ("X1-TEST-FAR", 3000, 4000)]:
        server.add_waypoint(symbol, x, y)
    server.add_ship("SHIP-1", "X1-TEST-A1", fuel=fuel)
    server.add_ship("SHIP-2", "X1-TEST-A1", fuel=fuel)
    return server


async def test_spawned_children_run_in_parallel_and_parent_collects_results():
    server = world()
    store = StateStore.in_memory()
    parent = FleetState(orders=ORDERS)
    final, _ = await run_actor(server, store, parent)
    assert final.status is Status.DONE
    assert final.arrived == ORDERS
    assert final.children == [] and final.spawned == []
    # Both ships departed before either docked: the children really ran concurrently.
    navigates = [i for i, c in enumerate(server.calls) if c.endswith("/navigate")]
    docks = [i for i, c in enumerate(server.calls) if c.endswith("/dock")]
    assert max(navigates) < min(docks)
    children = store.children_of(parent.actor_id)
    assert len(children) == 2
    assert all(store.get(c).status is Status.DONE and store.get(c).parent_id == parent.actor_id for c in children)


async def test_spawn_is_crash_safe():
    report = await assert_crash_safe(world, lambda: FleetState(orders=ORDERS))
    assert report.reference_calls == 2 * 3


async def test_spawn_inside_a_called_sub_actor_is_crash_safe():
    final, _ = await run_actor(world(), StateStore.in_memory(), WrapState(orders=ORDERS))
    assert final.result == ORDERS
    await assert_crash_safe(world, lambda: WrapState(orders=ORDERS))


async def test_failed_child_fails_parent_after_all_children_finish():
    server = world()
    server.ships["SHIP-2"].fuel = 10  # cannot reach X1-TEST-FAR
    final, _ = await run_actor(server, StateStore.in_memory(),
                               FleetState(orders={"SHIP-1": "X1-TEST-B2", "SHIP-2": "X1-TEST-FAR"}))
    assert final.status is Status.FAILED
    assert "ChildFailed" in final.last_error and "navigate" in final.last_error
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("DOCKED", "X1-TEST-B2")  # the healthy child still finished


async def test_spawn_without_supervisor_fails_at_once():
    server = world()
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock)
    final = await ActorRunner(FleetState(orders=ORDERS), ctx, store).run()
    assert final.status is Status.FAILED and "Supervisor" in final.last_error
    assert server.calls == []


# --- cascading removal -----------------------------------------------------------------------------------------


class BlockPhase(StrEnum):
    WAIT = "WAIT"


class BlockState(BaseState):
    kind: Literal["test_block"] = "test_block"
    phase: BlockPhase = BlockPhase.WAIT


async def block_wait(s: BlockState, ctx: StepContext) -> Outcome:
    await asyncio.Event().wait()  # never finishes on its own


class Block(Actor[BlockState]):
    State = BlockState
    steps = {BlockPhase.WAIT: block_wait}


class ParentPhase(StrEnum):
    SPAWN = "SPAWN"
    DONE = "DONE"


class ParentState(BaseState):
    kind: Literal["test_parent"] = "test_parent"
    phase: ParentPhase = ParentPhase.SPAWN


async def parent_spawn(s: ParentState, ctx: StepContext) -> Outcome:
    return Spawn([BlockState(), BlockState()], then=ParentPhase.DONE)


async def parent_done(s: ParentState, ctx: StepContext) -> Outcome:
    return None


class Parent(Actor[ParentState]):
    State = ParentState
    steps = {ParentPhase.SPAWN: parent_spawn, ParentPhase.DONE: parent_done}


async def test_removing_a_parent_removes_its_children():
    server = world()
    store = StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        parent = ParentState()
        supervisor.add(parent)
        for _ in range(20):
            await asyncio.sleep(0)
        children = store.children_of(parent.actor_id)
        assert len(children) == 2 and len(supervisor.snapshot()) == 3
        assert supervisor.snapshot()[0]["waiting_for"] == "2 spawned actor(s)"
        await supervisor.remove(parent.actor_id)
        assert supervisor.snapshot() == []
        assert store.load() == []
