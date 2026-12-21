"""Commands and SupervisorControl starting and cancelling actors."""
import pytest
from pydantic import ValidationError
from support.control import supervisor_for, world

from actors.navigate import NavigateState
from runtime.control import (
    CancelActor,
    HoldShips,
    PauseActor,
    StartActor,
    SupervisorControl,
    parse_command,
)
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore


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
        assert not (await control.execute(HoldShips(ships=["SHIP-1"]))).ok  # no dispatcher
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
