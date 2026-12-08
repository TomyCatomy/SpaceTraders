"""Spawn with wait=any."""
import asyncio
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from support.spawn import world

from actors.navigate import NavigateState
from harness.crash import assert_crash_safe, make_api, run_actor
from runtime.actor import Actor, Outcome, Spawn, StepContext
from runtime.state import BaseState, Status, newly_finished_children, running_children
from runtime.store import StateStore
from runtime.supervisor import Supervisor


class RelayPhase(StrEnum):
    SEND = "SEND"
    WATCH = "WATCH"


class RelayState(BaseState):
    """Sends each ship through its legs, one spawned NavigateTo per leg, starting a ship's next leg as soon as its
    previous one ends, while the other ships keep flying."""
    kind: Literal["test_relay"] = "test_relay"
    phase: RelayPhase = RelayPhase.SEND
    legs: dict[str, list[str]]  # ship -> destinations, in order
    next_leg: dict[str, int] = {}
    arrivals: list[str] = []  # "ship@waypoint", in the order the parent saw them
    wakes: int = 0


async def relay_send(s: RelayState, ctx: StepContext) -> Outcome:
    s.next_leg = {ship: 1 for ship in s.legs}
    return Spawn([NavigateState(ship=ship, dest=legs[0]) for ship, legs in s.legs.items()], then=RelayPhase.WATCH,
                 wait="any")


async def relay_watch(s: RelayState, ctx: StepContext) -> Outcome:
    s.wakes += 1
    more = []
    for hop in newly_finished_children(s, BaseState):
        if not isinstance(hop, NavigateState):
            s.arrivals.append(hop.kind)
            continue
        s.arrivals.append(f"{hop.ship}@{hop.location}")
        leg = s.next_leg[hop.ship]
        if leg < len(s.legs[hop.ship]):
            s.next_leg[hop.ship] = leg + 1
            more.append(NavigateState(ship=hop.ship, dest=s.legs[hop.ship][leg]))  # same ship: its lease is free
    if more:
        return Spawn(more, then=RelayPhase.WATCH, wait="any")
    return RelayPhase.WATCH if running_children(s) else None


class Relay(Actor[RelayState]):
    State = RelayState
    steps = {RelayPhase.SEND: relay_send, RelayPhase.WATCH: relay_watch}


LEGS = {"SHIP-1": ["X1-TEST-B2", "X1-TEST-A1", "X1-TEST-B2"], "SHIP-2": ["X1-TEST-C3"]}


class GatePhase(StrEnum):
    WAIT = "WAIT"


class GateState(BaseState):
    """Finishes when the test opens `GATES[name]` (FakeClock sleeps jump time, so flights cannot order events)."""
    kind: Literal["test_spawn_gate"] = "test_spawn_gate"
    phase: GatePhase = GatePhase.WAIT
    name: str


GATES: dict[str, asyncio.Event] = {}


async def gate_wait(s: GateState, ctx: StepContext) -> Outcome:
    await GATES[s.name].wait()
    return None


class Gate(Actor[GateState]):
    State = GateState
    steps = {GatePhase.WAIT: gate_wait}


class GatedRelayState(RelayState):
    """A relay with one more child, a gate, that keeps running until the test opens it."""
    kind: Literal["test_gated_relay"] = "test_gated_relay"


async def gated_send(s: GatedRelayState, ctx: StepContext) -> Outcome:
    GATES.setdefault(s.actor_id, asyncio.Event())
    spawn = await relay_send(s, ctx)
    return Spawn([*spawn.children, GateState(name=s.actor_id)], then=spawn.then, wait="any")


class GatedRelay(Actor[GatedRelayState]):
    State = GatedRelayState
    steps = {RelayPhase.SEND: gated_send, RelayPhase.WATCH: relay_watch}


async def wait_until(condition, limit: int = 5000) -> None:
    for _ in range(limit):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


async def test_wait_any_wakes_per_finished_child_and_spawns_more_while_others_run():
    server = world()
    store = StateStore.in_memory()
    parent = GatedRelayState(legs={"SHIP-1": LEGS["SHIP-1"]})
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        supervisor.add(parent)
        await wait_until(lambda: len(supervisor.get(parent.actor_id).arrivals) == 3)
        live = supervisor.get(parent.actor_id)
        # SHIP-1 flew its three legs, one spawned child each, while its sibling (the gate) kept running.
        assert live.arrivals == ["SHIP-1@X1-TEST-B2", "SHIP-1@X1-TEST-A1", "SHIP-1@X1-TEST-B2"]
        assert live.status is Status.RUNNING and live.wakes == 3
        assert server.ships["SHIP-1"].location == "X1-TEST-B2"
        await wait_until(lambda: supervisor.get(parent.actor_id).waiting_for is not None)
        live = supervisor.get(parent.actor_id)
        assert len(live.children) == 1 and live.waiting_for == "any of 1 spawned actor(s)"
        assert store.get(live.children[0]).kind == "test_spawn_gate" and supervisor.is_running(live.children[0])
        # Each finished leg's lease was released, so the next leg (same ship) could be spawned at once.
        assert supervisor.leases.snapshot() == {}
        GATES[parent.actor_id].set()
        final = await supervisor.wait(parent.actor_id)
    assert final.status is Status.DONE and final.arrivals[-1] == "test_spawn_gate"
    assert final.children == [] and final.spawned == [] and not final.wait_any
    children = [store.get(c) for c in store.children_of(parent.actor_id)]
    assert len(children) == 4 and all(c.status is Status.DONE for c in children)


async def test_wait_any_with_two_ships_finishes_when_the_last_child_does():
    final, _ = await run_actor(world(), StateStore.in_memory(), RelayState(legs=LEGS))
    assert final.status is Status.DONE and sorted(final.arrivals) == sorted(
        ["SHIP-1@X1-TEST-B2", "SHIP-1@X1-TEST-A1", "SHIP-1@X1-TEST-B2", "SHIP-2@X1-TEST-C3"])


async def test_wait_any_is_crash_safe():
    report = await assert_crash_safe(world, lambda: RelayState(legs=LEGS))
    assert report.scenarios == 2 * report.reference_calls


class TickPhase(StrEnum):
    START = "START"
    TICK = "TICK"


class TickState(BaseState):
    kind: Literal["test_tick"] = "test_tick"
    phase: TickPhase = TickPhase.START
    finish_early: bool = False  # try to finish at the first tick, with the child still running
    ticks: int = 0
    child_done: bool = False


async def tick_start(s: TickState, ctx: StepContext) -> Outcome:
    GATES.setdefault(s.actor_id, asyncio.Event())
    s.busy_until = ctx.clock.now() + timedelta(hours=1)
    return Spawn([GateState(name=s.actor_id)], then=TickPhase.TICK, wait="any")


async def tick(s: TickState, ctx: StepContext) -> Outcome:
    if s.finish_early:
        return None
    if newly_finished_children(s, GateState):
        s.child_done = True
        return None
    s.ticks += 1
    if s.ticks == 3:
        GATES[s.actor_id].set()  # the child finishes; the next wake is for it, long before the timer
    s.busy_until = ctx.clock.now() + timedelta(hours=1)
    return TickPhase.TICK


class Tick(Actor[TickState]):
    State = TickState
    steps = {TickPhase.START: tick_start, TickPhase.TICK: tick}


async def test_wait_any_also_wakes_when_busy_until_passes():
    server = world()
    start = server.clock.now()
    final, _ = await run_actor(server, StateStore.in_memory(), TickState())
    assert final.status is Status.DONE and final.child_done and final.ticks == 3
    assert server.clock.now() - start >= timedelta(hours=3)  # woke three times on the timer alone


async def test_a_wait_any_parent_cannot_finish_while_children_run():
    final, _ = await run_actor(world(), StateStore.in_memory(), TickState(finish_early=True))
    assert final.status is Status.FAILED and "still run" in final.last_error
