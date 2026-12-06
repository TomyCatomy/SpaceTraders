import asyncio
from typing import Any

import httpx

from actors.dispatcher import Dispatcher, DispatcherPhase, DispatcherPolicy, DispatcherState, JobRule
from actors.fetch import FetchShipsState
from actors.jobs import JOBS, ShipInfo
from actors.travel import TravelState
from harness.crash import Crash, CrashingTransport, make_api, run_actor, stored_claims
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.control import CancelActor, PauseActor, ResumeActor, SetPolicy, StartActor, parse_command
from runtime.leases import ship_lease
from runtime.state import BaseState, Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

A, B, C, FAR = "X1-TEST-A1", "X1-TEST-B2", "X1-TEST-C3", "X1-TEST-FAR"
STATION_B = {"job": "station", "params": {"waypoint": B}}


def world(ships: int = 3) -> FakeServer:
    server = FakeServer()
    for symbol, x, y in [(A, 0, 0), (B, 30, 40), (C, 60, 80), (FAR, 3000, 4000)]:
        server.add_waypoint(symbol, x, y, sells_fuel=symbol != FAR)
    for n in range(1, ships + 1):
        server.add_ship(f"SHIP-{n}", A)
    return server


def policy(*rules: dict[str, Any], **kwargs: Any) -> DispatcherPolicy:
    return DispatcherPolicy(rules=[JobRule(**r) for r in rules], rescan_seconds=None, **kwargs)


def supervisor_for(server: FakeServer, store: StateStore,
                   transport: httpx.AsyncBaseTransport | None = None) -> Supervisor:
    return Supervisor(StepContext(make_api(transport or server.transport()), server.clock), store)


async def settle(supervisor: Supervisor, dispatcher: Dispatcher, limit: int = 5000) -> None:
    """Run until the dispatcher is parked and no other actor runs. Raises what kills an actor (e.g. Crash)."""
    async def poll() -> None:
        for _ in range(limit):
            if supervisor.is_parked(dispatcher.actor_id) and len(supervisor.snapshot()) == 1:
                return
            await asyncio.sleep(0)
        raise AssertionError(f"not settled: {[(a['kind'], a['phase']) for a in supervisor.snapshot()]}")

    poller = asyncio.ensure_future(poll())
    watcher = asyncio.ensure_future(supervisor.wait(dispatcher.actor_id))  # raises if any actor dies of a Crash
    done, _ = await asyncio.wait({poller, watcher}, return_when=asyncio.FIRST_COMPLETED)
    for task in (poller, watcher):
        task.cancel()
    await asyncio.gather(poller, watcher, return_exceptions=True)
    (watcher if watcher in done else poller).result()


async def wait_for(condition, limit: int = 5000) -> None:
    for _ in range(limit):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not reached")


def jobs_in(store: StateStore, kind: str = "travel") -> list[BaseState]:
    return [s for s in store.load() if s.kind == kind]


def where(server: FakeServer) -> dict[str, tuple]:
    return {ship: info[:2] for ship, info in server.snapshot()["ships"].items()}


# --- assignment ----------------------------------------------------------------------------------------------------

async def test_assigns_idle_ships_by_rule_then_parks():
    server = world(ships=4)
    server.ships["SHIP-2"].role = "SATELLITE"
    server.ships["SHIP-4"].location = server.ships["SHIP-4"].origin = server.ships["SHIP-4"].destination = B
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy({**STATION_B, "roles": ["COMMAND"]}, reserved=["SHIP-3"]))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        assert where(server) == {"SHIP-1": ("DOCKED", B), "SHIP-2": ("DOCKED", A), "SHIP-3": ("DOCKED", A),
                                 "SHIP-4": ("DOCKED", B)}
        assert [j.ship for j in jobs_in(store)] == ["SHIP-1"]
        ships = {s["symbol"]: s for s in dispatcher.ships()}
        assert ships["SHIP-1"]["last_outcome"] == "station DONE" and ships["SHIP-3"]["reserved"]
        assert ships["SHIP-2"]["role"] == "SATELLITE" and ships["SHIP-1"]["assignment"] is None
        state = supervisor.get(dispatcher.actor_id)
        assert state.phase is DispatcherPhase.SCAN and state.awaiting_nudge and state.busy_until is None
        assert dispatcher.leases() == [] and dispatcher.policy()["reserved"] == ["SHIP-3"]
        assert {"name": "station", "description": JOBS.get("station").description} in dispatcher.jobs()
        # Scans: the first, then one per finished job (the ship it freed may need a new job).
        assert server.calls.count("GET /my/ships") == 2


async def test_ship_freed_by_a_manual_actor_is_picked_up():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        manual = TravelState(ship="SHIP-1", dest=C)
        supervisor.add(manual)  # holds SHIP-1 before the dispatcher's first scan
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        assert store.get(manual.actor_id).status is Status.DONE
        [manual_again, job] = jobs_in(store)
        assert manual_again.actor_id == manual.actor_id and job.dest == B
        assert where(server) == {"SHIP-1": ("DOCKED", B)}


async def test_set_policy_is_validated_persisted_and_applied_at_once():
    server = world(ships=2)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        assert jobs_in(store) == []
        bad = await dispatcher.execute(SetPolicy(policy={"rules": [{"job": "no_such_job"}]}))
        assert not bad.ok and "no_such_job" in bad.error
        invalid = await dispatcher.execute(parse_command({"type": "set_policy", "policy": {"rescan_seconds": -1}}))
        assert not invalid.ok and "ValidationError" in invalid.error

        result = await dispatcher.execute(SetPolicy(policy={"rules": [STATION_B], "rescan_seconds": None}))
        assert result.ok and result.state["policy"]["rules"][0]["params"] == {"waypoint": B}
        assert store.get(dispatcher.actor_id).policy.rules[0].job == "station"  # saved
        await settle(supervisor, dispatcher)
        assert where(server) == {"SHIP-1": ("DOCKED", B), "SHIP-2": ("DOCKED", B)}


async def test_cancelled_job_holds_the_ship_until_the_next_policy():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy({"job": "station", "params": {"waypoint": C}}))
        await dispatcher.start()
        await wait_for(lambda: jobs_in(store))
        [job] = jobs_in(store)
        assert (await dispatcher.execute(CancelActor(actor_id=job.actor_id))).ok
        await settle(supervisor, dispatcher)
        assert store.get(job.actor_id).status is Status.CANCELLED and len(jobs_in(store)) == 1
        [ship] = dispatcher.ships()
        assert ship["held"] and ship["last_outcome"].startswith("station CANCELLED")

        assert (await dispatcher.execute(SetPolicy(policy=dispatcher.policy()))).ok
        await settle(supervisor, dispatcher)
        assert len(jobs_in(store)) == 2 and where(server) == {"SHIP-1": ("DOCKED", C)}


async def test_failed_jobs_back_off():
    server = world(ships=1)
    server.ships["SHIP-1"].fuel = 10  # FAR is out of reach and sells no fuel: TravelTo fails (no route)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy({"job": "station", "params": {"waypoint": FAR}}))
        await dispatcher.start()
        await wait_for(lambda: supervisor.is_parked(dispatcher.actor_id)
                       and supervisor.get(dispatcher.actor_id).job_failures)
        state = supervisor.get(dispatcher.actor_id)
        assert state.job_failures == {"SHIP-1": 1} and "NoRouteError" in state.last_outcome["SHIP-1"]
        assert state.busy_until == state.retry_after["SHIP-1"]  # parked until the backoff ends
        await wait_for(lambda: supervisor.get(dispatcher.actor_id).job_failures.get("SHIP-1") == 2)
        state = supervisor.get(dispatcher.actor_id)
        assert state.retry_after["SHIP-1"] - server.clock.now() > (state.busy_until - server.clock.now()) / 2


async def test_dispatcher_commands_and_guards():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        assert not (await dispatcher.execute(PauseActor(actor_id="x"))).ok  # not started
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        twin = await dispatcher.execute(StartActor(state={"kind": "dispatcher"}))
        assert not twin.ok and "already running" in twin.error
        assert not (await dispatcher.execute(CancelActor(actor_id=dispatcher.actor_id))).ok

        # A paused dispatcher assigns nothing, even when nudged; on resume it reconciles and scans.
        assert (await dispatcher.execute(PauseActor(actor_id=dispatcher.actor_id))).ok
        assert (await dispatcher.execute(SetPolicy(policy={"rules": [STATION_B], "rescan_seconds": None}))).ok
        await asyncio.sleep(0)
        assert jobs_in(store) == []
        assert (await dispatcher.execute(ResumeActor(actor_id=dispatcher.actor_id))).ok
        await settle(supervisor, dispatcher)
        assert where(server) == {"SHIP-1": ("DOCKED", B)}

        # Manual start of a job through the dispatcher.
        manual = await dispatcher.execute(StartActor(state={"kind": "travel", "ship": "SHIP-1", "dest": A}))
        assert manual.ok
        await settle(supervisor, dispatcher)
        assert where(server) == {"SHIP-1": ("DOCKED", B)}  # went to A, then the station job brought it back


async def test_policy_and_assignments_survive_a_restart():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        first_id = await dispatcher.start()
        await wait_for(lambda: supervisor.get(first_id).assignments)
        job_id = supervisor.get(first_id).assignments["SHIP-1"].actor_id
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())  # the stored policy wins
        assert await dispatcher.start() == first_id
        assert dispatcher.policy()["rules"][0]["job"] == "station"
        assert supervisor.get(first_id).assignments["SHIP-1"].actor_id == job_id
        await settle(supervisor, dispatcher)
        assert [j.actor_id for j in jobs_in(store)] == [job_id] and where(server) == {"SHIP-1": ("DOCKED", B)}
        assert len(jobs_in(store, "dispatcher")) == 1


async def test_start_does_not_start_a_job_twice():
    """A crash after START added the job but before the dispatcher's step was saved: the rerun only records it."""
    server = world(ships=1)
    store = StateStore.in_memory()
    job = TravelState(ship="SHIP-1", dest=B)
    store.save(job)
    state = DispatcherState(policy=policy(STATION_B), phase=DispatcherPhase.START, pending=job,
                            pending_ship="SHIP-1", pending_job="station")
    store.save(state)
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor)
        assert await dispatcher.start() == state.actor_id
        await settle(supervisor, dispatcher)
    assert [j.actor_id for j in jobs_in(store)] == [job.actor_id]
    assert store.get(state.actor_id).last_outcome == {"SHIP-1": "station DONE"}


async def test_fetch_ships_reads_every_page():
    server = world(ships=23)
    final, calls = await run_actor(server, StateStore.in_memory(), FetchShipsState())
    assert len(final.result) == 23 and calls == 2
    assert ShipInfo.from_ship(final.result[0]).waypoint == A


# --- crash replay --------------------------------------------------------------------------------------------------

class DeadAfterCrash(CrashingTransport):
    """Once crashed, the process is dead: no later request reaches the server."""

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.crash_at is not None and self.count > self.crash_at:
            raise Crash("dead")
        return await super().handle_async_request(request)


async def run_dispatcher(server: FakeServer, store: StateStore, crash_at: int | None = None,
                         mode: str = "before") -> int:
    transport = DeadAfterCrash(server, crash_at, mode)
    async with supervisor_for(server, store, transport) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
    return transport.count


async def test_dispatcher_is_crash_safe():
    """Crash before and after every request; after a restart every ship gets exactly one job and arrives."""
    reference = world()
    reference_store = StateStore.in_memory()
    reference_calls = await run_dispatcher(reference, reference_store)
    expected = reference.snapshot()
    assert len(jobs_in(reference_store)) == 3

    for mode in ("before", "after"):
        for crash_at in range(reference_calls):
            server, store = world(), StateStore.in_memory()
            where_ = f"crash {mode} request {crash_at}"
            try:
                await run_dispatcher(server, store, crash_at, mode)
            except Crash:
                pass
            else:
                raise AssertionError(f"{where_}: expected a crash")
            assert store.leases() == stored_claims(store), f"{where_}: stored leases disagree with stored states"
            await run_dispatcher(server, store)
            assert server.snapshot() == expected, where_
            jobs = jobs_in(store)
            assert sorted(j.ship for j in jobs) == ["SHIP-1", "SHIP-2", "SHIP-3"], f"{where_}: jobs {jobs}"
            assert all(j.status is Status.DONE for j in jobs), where_
            assert store.leases() == {} and len(jobs_in(store, "dispatcher")) == 1, where_


def test_station_job_declines_when_there():
    ship = ShipInfo(symbol="S", role="COMMAND", frame="F", system="X1-TEST", waypoint=B, nav_status="DOCKED")
    assert JOBS.get("station").factory(ship, {"waypoint": B}) is None
    job = JOBS.get("station").factory(ship, {"waypoint": A, "dock": False})
    assert isinstance(job, TravelState) and not job.dock and ship_lease("S") in job.tree_claims()
