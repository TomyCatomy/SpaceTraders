"""The `station` job with `then`: when the trip ends the ship is handed to a job, or held, never left idle."""
import asyncio

import httpx
import pytest
from support.allocation import held, holder_kinds, quiet
from support.buy_and_hand import until
from support.dispatcher import A, B, C, jobs_in, policy, settle, supervisor_for, where, world

import actors.stay  # noqa: F401 - registers the stay job
from actors.dispatcher import Dispatcher
from actors.jobs import ShipInfo, station
from actors.station import StationState
from actors.travel import TravelState
from harness.crash import Crash, CrashingTransport, stored_claims
from harness.fake_server import FakeServer
from runtime.control import ErrorKind, StartOperation
from runtime.store import StateStore

BACK_TO_A = {"job": "station", "params": {"waypoint": A}}  # the default job: an idle ship away from A goes back
HOLD = {"hold": True}
STAY_C = {"job": "station", "params": {"waypoint": C, "stay": True}}


class DeadAfterCrash(CrashingTransport):
    """Once crashed, the process is dead: no later request reaches the server."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.crash_at is not None and self.count > self.crash_at:
            raise Crash("dead")
        return await super().handle_async_request(request)


def to(waypoint: str, then: dict | None) -> StartOperation:
    return StartOperation(kind="station", ships={"ship": ["SHIP-1"]}, params={"waypoint": waypoint, "then": then})


async def run(server: FakeServer, store: StateStore, then: dict, crash_at: int | None = None,
              mode: str = "before") -> int:
    """Send SHIP-1 to C with `then` (unless the store has the trip) and run until everything has settled."""
    transport = DeadAfterCrash(server, crash_at, mode)
    steady = quiet if "job" in then else settle  # settle: only the dispatcher runs (it raises a Crash it sees)
    async with supervisor_for(server, store, transport) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(BACK_TO_A))
        await dispatcher.start()
        await steady(supervisor, dispatcher)
        if not jobs_in(store, "station"):
            assert (await dispatcher.execute(to(C, then))).ok
        await until_alive(supervisor, dispatcher, lambda: all(s.finished for s in jobs_in(store, "station"))
                          and not dispatcher._dispatcher_state().handovers)
        await steady(supervisor, dispatcher)
    return transport.count


async def until_alive(supervisor, dispatcher: Dispatcher, condition) -> None:
    """`until(condition)`, raising a Crash that kills any actor meanwhile (Supervisor.wait raises it)."""
    poller = asyncio.ensure_future(until(condition))
    watcher = asyncio.ensure_future(supervisor.wait(dispatcher.actor_id))
    done, _ = await asyncio.wait({poller, watcher}, return_when=asyncio.FIRST_COMPLETED)
    for task in (poller, watcher):
        task.cancel()
    await asyncio.gather(poller, watcher, return_exceptions=True)
    (watcher if watcher in done else poller).result()


def ship_info(waypoint: str = A) -> ShipInfo:
    return ShipInfo(symbol="SHIP-1", role="COMMAND", frame="FRAME_FRIGATE", system="X1-TEST", waypoint=waypoint,
                    nav_status="DOCKED")


def test_the_factory_without_then_is_unchanged_and_checks_then():
    assert isinstance(station(ship_info(), {"waypoint": B}), TravelState)
    assert station(ship_info(B), {"waypoint": B}) is None
    state = station(ship_info(B), {"waypoint": B, "then": {"job": "station", "params": {"waypoint": B, "stay": True}}})
    assert isinstance(state, StationState) and state.info["symbol"] == "SHIP-1"
    with pytest.raises(ValueError):
        station(ship_info(), {"waypoint": B, "then": {"job": "no_such_job"}})
    with pytest.raises(ValueError):
        station(ship_info(), {"waypoint": B, "then": {"hold": False}})


async def test_then_job_starts_the_job_on_arrival_and_then_hold_holds_the_ship():
    for then, kinds in [(STAY_C, ["stay"]), (HOLD, [])]:
        server, store = world(ships=1), StateStore.in_memory()
        await run(server, store, then)
        assert where(server) == {"SHIP-1": ("DOCKED", C)}
        [trip] = jobs_in(store, "station")
        assert trip.status.value == "DONE" and trip.handed.to == ("job" if kinds else "held")
        assert jobs_in(store, "travel") == []  # the trip is the station's own; never sent back to A
        assert [s.kind for s in store.load() if s.kind == "stay"] == kinds


async def test_bad_then_is_refused_before_anything_starts():
    async with supervisor_for(world(ships=1), StateStore.in_memory()) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        for then in ({"job": "no_such_job"}, {"actor": "no-such-actor"}, {"hold": True, "job": "station"}):
            result = await dispatcher.execute(to(C, then))
            assert result.error_kind is ErrorKind.INVALID, then
        assert jobs_in(supervisor.store, "station") == [] and holder_kinds(supervisor, "SHIP-1") == []


async def test_without_then_the_ship_is_idle_on_arrival_as_before():
    server, store = world(ships=1), StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(BACK_TO_A))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        result = await dispatcher.execute(to(C, None))
        assert result.ok and result.state["kind"] == "travel"
        await until(lambda: len(jobs_in(store, "travel")) == 2)  # the dispatcher sent it back to A
        await settle(supervisor, dispatcher)
        assert where(server) == {"SHIP-1": ("DOCKED", A)} and held(dispatcher) == []


async def test_station_then_hold_is_crash_safe_at_every_request():
    reference = world(ships=1)
    calls = await run(reference, StateStore.in_memory(), HOLD)
    expected = reference.snapshot()
    for mode in ("before", "after"):
        for crash_at in range(calls):
            server, store = world(ships=1), StateStore.in_memory()
            where_ = f"crash {mode} request {crash_at}"
            with pytest.raises(Crash):
                await run(server, store, HOLD, crash_at, mode)
            assert store.leases() == stored_claims(store), where_
            await run(server, store, HOLD)
            assert server.snapshot() == expected and store.leases() == {}, where_
            assert jobs_in(store, "travel") == [], where_
            [dispatcher] = [s for s in store.load() if s.kind == "dispatcher"]
            assert dispatcher.held == ["SHIP-1"] and not dispatcher.handovers, where_


@pytest.mark.parametrize("name, nth", [("_let_go", 1), ("_start_handed_job", 1), ("_let_go", 2)])
async def test_a_station_handover_cut_short_by_a_crash_completes_after_the_restart(monkeypatch, name, nth):
    calls, original = [], getattr(Dispatcher, name)

    async def patched(dispatcher, *args):
        calls.append(name)
        if len(calls) == nth:
            raise Crash(f"crash in {name} #{nth}")
        return await original(dispatcher, *args)
    monkeypatch.setattr(Dispatcher, name, patched)
    server, store = world(ships=1), StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(BACK_TO_A))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        assert (await dispatcher.execute(to(C, STAY_C))).ok
        await until(lambda: len(calls) >= nth)
    assert store.leases() == stored_claims(store)
    monkeypatch.undo()
    await run(server, store, STAY_C)
    assert sorted((s.kind, s.status.value) for s in store.load() if s.kind in ("station", "stay")) == [
        ("station", "DONE"), ("stay", "RUNNING")]
    assert jobs_in(store, "travel") == [] and where(server) == {"SHIP-1": ("DOCKED", C)}
