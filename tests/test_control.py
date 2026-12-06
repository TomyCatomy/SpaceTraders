import asyncio
from enum import StrEnum
from typing import Literal

import pytest
from pydantic import ValidationError

from actors.navigate import NavigateState
from actors.travel import TravelState
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import Actor, Outcome, Spawn, StepContext
from runtime.control import (
    CancelActor,
    PauseActor,
    ResumeActor,
    SetPolicy,
    StartActor,
    SupervisorControl,
    parse_command,
)
from runtime.leases import ship_lease
from runtime.state import BaseState, Status, finished_children
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    server.add_ship("SHIP-2", "X1-TEST-A1")
    return server


def supervisor_for(server: FakeServer, store: StateStore) -> Supervisor:
    return Supervisor(StepContext(make_api(server.transport()), server.clock), store)


async def spin(times: int = 50) -> None:
    for _ in range(times):
        await asyncio.sleep(0)


# --- test actors ---------------------------------------------------------------------------------------------------

GATES: dict[str, asyncio.Event] = {}


class GatePhase(StrEnum):
    FIRST = "FIRST"
    SECOND = "SECOND"


class GateState(BaseState):
    """Its first step blocks until the test opens GATES[gate]: a step in flight that the test controls."""
    kind: Literal["test_gate"] = "test_gate"
    phase: GatePhase = GatePhase.FIRST
    gate: str
    steps_done: int = 0


async def gate_first(s: GateState, ctx: StepContext) -> Outcome:
    await GATES[s.gate].wait()
    s.steps_done += 1
    return GatePhase.SECOND


async def gate_second(s: GateState, ctx: StepContext) -> Outcome:
    s.steps_done += 1
    return None


class Gate(Actor[GateState]):
    State = GateState
    steps = {GatePhase.FIRST: gate_first, GatePhase.SECOND: gate_second}


class IdlePhase(StrEnum):
    PARK = "PARK"
    END = "END"


class IdleState(BaseState):
    """Holds a ship and waits until nudged, then finishes."""
    kind: Literal["test_idle"] = "test_idle"
    phase: IdlePhase = IdlePhase.PARK
    ship: str

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


async def idle_park(s: IdleState, ctx: StepContext) -> Outcome:
    s.awaiting_nudge = True
    return IdlePhase.END


async def idle_end(s: IdleState, ctx: StepContext) -> Outcome:
    return None


class Idle(Actor[IdleState]):
    State = IdleState
    steps = {IdlePhase.PARK: idle_park, IdlePhase.END: idle_end}


class CrewPhase(StrEnum):
    SPAWN = "SPAWN"
    COLLECT = "COLLECT"


class CrewState(BaseState):
    kind: Literal["test_crew"] = "test_crew"
    phase: CrewPhase = CrewPhase.SPAWN
    ships: list[str]


async def crew_spawn(s: CrewState, ctx: StepContext) -> Outcome:
    return Spawn([IdleState(ship=ship) for ship in s.ships], then=CrewPhase.COLLECT)


async def crew_collect(s: CrewState, ctx: StepContext) -> Outcome:
    finished_children(s, IdleState)
    return None


class Crew(Actor[CrewState]):
    State = CrewState
    steps = {CrewPhase.SPAWN: crew_spawn, CrewPhase.COLLECT: crew_collect}


# --- commands ------------------------------------------------------------------------------------------------------

def test_commands_parse_from_json():
    assert parse_command('{"type": "pause", "actor_id": "a1"}') == PauseActor(actor_id="a1")
    start = parse_command({"type": "start", "state": {"kind": "navigate", "ship": "S", "dest": "W"}})
    assert isinstance(start, StartActor)
    with pytest.raises(ValidationError):
        parse_command('{"type": "explode"}')


async def test_supervisor_control_starts_and_cancels_actors_keeping_history():
    server = world()
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        control = SupervisorControl(supervisor)
        spec = NavigateState(ship="SHIP-1", dest="X1-TEST-B2").model_dump(mode="json", include={"kind", "ship", "dest"})
        started = await control.execute(parse_command({"type": "start", "state": spec}))
        assert started.ok and started.state["kind"] == "navigate"
        [lease] = control.leases()
        assert lease["resource"] == ship_lease("SHIP-1") and lease["ship"] == "SHIP-1"
        assert lease["actor_id"] == started.actor_id and lease["actor_kind"] == "navigate"
        assert lease["ship_data"] is None and not lease["actor_paused"]  # nothing cached yet
        assert [a["actor_id"] for a in control.actors()] == [started.actor_id]

        taken = await control.execute(StartActor(state=spec))
        assert not taken.ok and "LeaseConflict" in taken.error
        unknown = await control.execute(StartActor(state={"kind": "no_such_kind"}))
        assert not unknown.ok and "unknown state kind" in unknown.error
        again = await control.execute(StartActor(state={**spec, "actor_id": started.actor_id}))
        assert not again.ok and "already exists" in again.error
        assert not (await control.execute(SetPolicy(policy={}))).ok  # no dispatcher
        assert not (await control.execute(PauseActor(actor_id="nobody"))).ok

        cancelled = await control.execute(CancelActor(actor_id=started.actor_id))
        assert cancelled.ok and cancelled.actor_ids == [started.actor_id]
        assert control.actors() == [] and control.leases() == [] and store.leases() == {}
        assert supervisor.leases.snapshot() == {}
        assert store.get(started.actor_id).status is Status.CANCELLED  # kept as history
        assert control.actor(started.actor_id)["status"] == "CANCELLED"
        assert server.calls == []  # cancelled before its first step
        assert not (await control.execute(CancelActor(actor_id=started.actor_id))).ok  # already finished
    async with supervisor_for(server, store) as supervisor:
        assert supervisor.resume_all() == 0


async def test_pause_waits_for_the_step_in_flight_and_resume_continues():
    GATES["pause"] = asyncio.Event()
    store = StateStore.in_memory()
    async with supervisor_for(world(), store) as supervisor:
        state = GateState(gate="pause")
        supervisor.add(state)
        await spin()
        pausing = asyncio.ensure_future(supervisor.pause(state.actor_id))
        await spin()
        assert not pausing.done()  # the first step is still in flight
        GATES["pause"].set()
        [paused] = await pausing
        assert paused.paused and paused.steps_done == 1 and paused.phase is GatePhase.SECOND
        await spin()
        live = supervisor.get(state.actor_id)
        assert live.steps_done == 1 and live.status is Status.RUNNING and live.waiting_for == "paused"
        assert store.get(state.actor_id).paused
        await supervisor.resume(state.actor_id)
        final = await supervisor.wait(state.actor_id)
        assert final.status is Status.DONE and final.steps_done == 2 and not final.paused


async def test_pause_survives_a_restart_and_resume_reconciles():
    server = world()
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        control = SupervisorControl(supervisor)
        trip = TravelState(ship="SHIP-1", dest="X1-TEST-B2")
        supervisor.add(trip)
        result = await control.execute(PauseActor(actor_id=trip.actor_id))
        assert result.ok and result.state["paused"]
        assert store.leases() == {ship_lease("SHIP-1"): [trip.actor_id]}  # a paused actor keeps its ship
        assert control.leases()[0]["actor_paused"]
    assert server.calls == []

    async with supervisor_for(server, store) as supervisor:
        assert supervisor.resume_all() == 1
        await spin()
        assert server.calls == []  # still paused after the restart
        assert supervisor.leases.snapshot() == {ship_lease("SHIP-1"): [trip.actor_id]}
        assert (await SupervisorControl(supervisor).execute(ResumeActor(actor_id=trip.actor_id))).ok
        final = await supervisor.wait(trip.actor_id)
    assert final.status is Status.DONE
    assert server.snapshot()["ships"]["SHIP-1"][:2] == ("DOCKED", "X1-TEST-B2")


async def test_cancel_cancels_spawned_children_and_releases_their_ships():
    store = StateStore.in_memory()
    async with supervisor_for(world(), store) as supervisor:
        crew = CrewState(ships=["SHIP-1", "SHIP-2"])
        supervisor.add(crew)
        await spin()
        children = store.children_of(crew.actor_id)
        assert len(children) == 2 and all(supervisor.is_parked(c) for c in children)
        assert len(supervisor.leases.snapshot()) == 2

        states = await supervisor.cancel(crew.actor_id)
        assert [s.actor_id for s in states] == [crew.actor_id, *children]
        assert all(store.get(a).status is Status.CANCELLED for a in [crew.actor_id, *children])
        assert supervisor.snapshot() == [] and supervisor.leases.snapshot() == {} and store.leases() == {}
        assert len(store.load()) == 3  # rows kept as history


async def test_pause_and_resume_reach_spawned_children():
    store = StateStore.in_memory()
    async with supervisor_for(world(), store) as supervisor:
        crew = CrewState(ships=["SHIP-1", "SHIP-2"])
        supervisor.add(crew)
        await spin()
        children = store.children_of(crew.actor_id)
        paused = await supervisor.pause(crew.actor_id)
        assert len(paused) == 3 and all(s.paused for s in paused)
        for child in children:
            supervisor.nudge(child)  # a paused actor runs no step, nudged or not
        await spin()
        assert all(not store.get(c).finished for c in children)

        await supervisor.resume(crew.actor_id)
        await spin()
        for child in children:
            supervisor.nudge(child)
        final = await supervisor.wait(crew.actor_id)
        assert final.status is Status.DONE
        assert all(store.get(c).status is Status.DONE for c in children)


async def test_cancelling_a_spawned_child_fails_its_waiting_parent():
    store = StateStore.in_memory()
    async with supervisor_for(world(), store) as supervisor:
        crew = CrewState(ships=["SHIP-1", "SHIP-2"])
        supervisor.add(crew)
        await spin()
        first, second = store.children_of(crew.actor_id)
        await supervisor.cancel(first)
        supervisor.nudge(second)
        final = await supervisor.wait(crew.actor_id)
        assert final.status is Status.FAILED and "cancelled" in final.last_error


async def test_cancel_of_a_stored_actor_without_a_task():
    store = StateStore.in_memory()
    idle = IdleState(ship="SHIP-1")
    store.save(idle)
    async with supervisor_for(world(), store) as supervisor:
        [state] = await supervisor.cancel(idle.actor_id)
        assert state.status is Status.CANCELLED and store.leases() == {}
        with pytest.raises(KeyError):
            await supervisor.pause("nobody")
