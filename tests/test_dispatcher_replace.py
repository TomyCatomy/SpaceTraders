"""`assign_job` with `replace`: the single-ship actor holding the ship is cancelled and the new job started, in one
command, the ship never given a default job in between; ships of pools, extractions and the like are refused."""
import pytest
from support.allocation import allocation_world, held, holder_kinds, quiet, start_pool
from support.dispatcher import A, B, C, policy, settle, supervisor_for, wait_for, world

import actors.dispatcher.replace as replace_module
import actors.stay  # noqa: F401 - registers the stay job
from actors.dispatcher import Dispatcher
from actors.multi_ship import AllocationError
from actors.scout import ScoutProbeState
from harness.crash import Crash
from runtime.control import AssignJob, ErrorKind
from runtime.events import EventType
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

STAY_A = {"job": "stay", "params": {"waypoint": A}}  # the default job: every idle ship stays at A


def rows(store_or_supervisor, ship: str) -> list[tuple[str, str]]:
    """(kind, status) of every actor that commanded `ship`, oldest first."""
    store = getattr(store_or_supervisor, "store", store_or_supervisor)
    return [(s.kind, s.status.value) for s in store.load() if getattr(s, "ship", None) == ship]


def replace(ship: str, job: str, **params) -> AssignJob:
    return AssignJob(ship=ship, job=job, params=params, replace=True)


async def test_replace_cancels_a_stay_then_a_station_and_starts_each_new_job_at_once():
    async with allocation_world(policy(STAY_A), ships=1) as (supervisor, dispatcher):
        [old] = [s for s in supervisor.running() if s.kind == "stay"]
        events = supervisor.events.subscribe()
        station = await dispatcher.execute(replace("SHIP-1", "station", waypoint=C))
        assert station.ok, station.error
        assert station.cancelled == [old.actor_id] and station.state["kind"] == "travel"
        assert supervisor.get(old.actor_id).status is Status.CANCELLED
        assert dispatcher._dispatcher_state().assignments["SHIP-1"].actor_id == station.actor_id
        stay = await dispatcher.execute(replace("SHIP-1", "stay", waypoint=B))  # the trip may have ended meanwhile
        assert stay.ok and stay.cancelled == [station.actor_id]
        await quiet(supervisor, dispatcher)
        [first, trip, last] = rows(supervisor, "SHIP-1")  # no default job (stay at A) in between
        assert first == ("stay", "CANCELLED") and trip[0] == "travel" and last == ("stay", "RUNNING")
        assert supervisor.get(stay.actor_id).at == B and held(dispatcher) == []
        assert not dispatcher._dispatcher_state().replacements
        started = [e.detail for e in iter(events.get_nowait, None) if e.type is EventType.JOB_STARTED]
        assert [d["replaced"] for d in started] == [old.actor_id, station.actor_id]


async def test_replace_cancels_a_scout_probe_of_its_own():
    async with allocation_world(ships=1) as (supervisor, dispatcher):
        probe = ScoutProbeState(ship="SHIP-1", system="X1-TEST", markets=[A, B])
        supervisor.add(probe)
        result = await dispatcher.execute(replace("SHIP-1", "stay", waypoint=C))
        assert result.ok and result.cancelled == [probe.actor_id]
        await quiet(supervisor, dispatcher)
        assert holder_kinds(supervisor, "SHIP-1") == ["stay"]


async def test_replace_of_a_free_ship_is_a_plain_assignment_and_without_replace_nothing_changes():
    async with allocation_world(policy(STAY_A), ships=2) as (supervisor, dispatcher):
        [old] = [s for s in supervisor.running() if s.kind == "stay" and s.ship == "SHIP-1"]
        refused = await dispatcher.execute(AssignJob(ship="SHIP-1", job="stay", params={"waypoint": B}))
        assert refused.error_kind is ErrorKind.CONFLICT and refused.cancelled == []
        assert supervisor.get(old.actor_id).status is Status.RUNNING
        await supervisor.cancel(old.actor_id)  # SHIP-1 is held now, and free
        free = await dispatcher.execute(replace("SHIP-1", "stay", waypoint=B))
        assert free.ok and free.cancelled == [] and held(dispatcher) == []


async def test_a_job_that_cannot_start_cancels_nothing():
    async with allocation_world(policy(STAY_A), ships=1) as (supervisor, dispatcher):
        [old] = [s for s in supervisor.running() if s.kind == "stay"]
        for command in (replace("SHIP-1", "no_such_job"), replace("SHIP-1", "station", waypoint=A)):
            result = await dispatcher.execute(command)  # unknown; declined (the ship is at A)
            assert result.error_kind is ErrorKind.INVALID and result.cancelled == []
        assert supervisor.get(old.actor_id).status is Status.RUNNING and held(dispatcher) == []


async def test_replace_refuses_a_pool_member_and_names_the_route():
    async with allocation_world(ships=2) as (supervisor, dispatcher):
        pool = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"])
        await quiet(supervisor, dispatcher)
        result = await dispatcher.execute(replace("SHIP-1", "stay", waypoint=B))
        assert result.error_kind is ErrorKind.CONFLICT and "NotReplaceable" in result.error
        assert f"/operations/{pool}/ships/remove" in result.error and held(dispatcher) == []
        assert "multi_ship" in holder_kinds(supervisor, "SHIP-1")


async def test_replace_refuses_an_extraction_member():
    from support.extraction import extraction
    from support.extraction import world as extraction_world
    server, store = extraction_world(), StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        state = extraction()
        supervisor.add(state)
        result = await dispatcher.execute(replace("T1", "stay", waypoint="X1-TEST-A1"))
        assert result.error_kind is ErrorKind.CONFLICT and f"/operations/{state.actor_id}/ships/remove" in result.error
        assert supervisor.get(state.actor_id).status is Status.RUNNING


class _CrashAt:
    """Make `owner.name` die (Crash: the process ends) on its first call, after doing its work when `after`."""

    def __init__(self, monkeypatch, owner, name: str, after: bool):
        self.crashed, original = False, getattr(owner, name)

        def crash() -> None:
            self.crashed = True
            raise Crash(f"crash {'after' if after else 'in'} {name}")

        async def async_patched(*args):
            if after:
                await original(*args)
            crash()

        def patched(*args):
            if after:
                original(*args)
            crash()
        monkeypatch.setattr(owner, name, async_patched if name != "_assigned" else patched)


@pytest.mark.parametrize("owner, name, after", [
    (Supervisor, "cancel", False),  # recorded and held, the old actor still runs (cancelled after the restart)
    (Supervisor, "cancel", True),  # the old actor cancelled, no job built yet
    (replace_module, "_assigned", False),  # the job built and started, not recorded as an assignment yet
])
async def test_a_replacement_cut_short_by_a_crash_completes_after_the_restart(monkeypatch, owner, name, after):
    server, store = world(ships=1), StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STAY_A))
        await dispatcher.start()
        await wait_for(lambda: holder_kinds(supervisor, "SHIP-1") == ["stay"])
        crash = _CrashAt(monkeypatch, owner, name, after)
        with pytest.raises(Crash):
            await dispatcher.execute(replace("SHIP-1", "stay", waypoint=B))
    assert crash.crashed and "SHIP-1" in store.get(dispatcher.actor_id).held  # never idle: held, its record kept
    assert store.get(dispatcher.actor_id).replacements
    monkeypatch.undo()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STAY_A))
        await dispatcher.start()
        await wait_for(lambda: not dispatcher._dispatcher_state().replacements)
        await quiet(supervisor, dispatcher)
        assert rows(store, "SHIP-1") == [("stay", "CANCELLED"), ("stay", "RUNNING")]
        [new] = [s for s in supervisor.running() if s.kind == "stay"]
        assert new.at == B and held(dispatcher) == []
        assert dispatcher._dispatcher_state().assignments["SHIP-1"].actor_id == new.actor_id


async def test_a_job_that_cannot_start_after_the_cancel_leaves_the_ship_held(monkeypatch):
    async def refuse(dispatcher, ship, record):
        raise AllocationError("declined now")
    monkeypatch.setattr(Dispatcher, "_replacement_job", refuse)
    async with allocation_world(policy(STAY_A), ships=1) as (supervisor, dispatcher):
        [old] = [s for s in supervisor.running() if s.kind == "stay"]
        result = await dispatcher.execute(replace("SHIP-1", "stay", waypoint=B))
        assert not result.ok and result.cancelled == [old.actor_id] and "declined now" in result.error
        await quiet(supervisor, dispatcher)
        assert held(dispatcher) == ["SHIP-1"] and holder_kinds(supervisor, "SHIP-1") == []
        assert not dispatcher._dispatcher_state().replacements
