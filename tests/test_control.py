import pytest
from pydantic import ValidationError

from actors.navigate import NavigateState
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.control import CancelActor, PauseActor, StartActor, SupervisorHeadquarters, parse_command
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def test_commands_parse_from_json():
    assert parse_command('{"type": "pause", "actor_id": "a1"}') == PauseActor(actor_id="a1")
    start = parse_command({"type": "start", "state": {"kind": "navigate", "ship": "S", "dest": "W"}})
    assert isinstance(start, StartActor)
    with pytest.raises(ValidationError):
        parse_command('{"type": "explode"}')


async def test_supervisor_headquarters_starts_and_cancels_actors():
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    store = StateStore.in_memory()
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        hq = SupervisorHeadquarters(supervisor)
        spec = NavigateState(ship="SHIP-1", dest="X1-TEST-B2").model_dump(mode="json", include={"kind", "ship", "dest"})
        started = await hq.execute(parse_command({"type": "start", "state": spec}))
        assert started.ok and hq.leases() == {ship_lease("SHIP-1"): [started.actor_id]}
        assert [a["actor_id"] for a in hq.actors()] == [started.actor_id]

        taken = await hq.execute(StartActor(state=spec))
        assert not taken.ok and "LeaseConflict" in taken.error
        unknown = await hq.execute(StartActor(state={"kind": "no_such_kind"}))
        assert not unknown.ok and "unknown state kind" in unknown.error
        assert not (await hq.execute(PauseActor(actor_id=started.actor_id))).ok  # not implemented yet

        assert (await hq.execute(CancelActor(actor_id=started.actor_id))).ok
        assert hq.actors() == [] and hq.leases() == {} and store.leases() == {}
        assert store.load(Status.RUNNING) == []
