"""Dispatcher commands, restarts, paging and crash safety."""
import asyncio

import httpx
from support.dispatcher import (
    STATION_B,
    STATION_B_RULE,
    A,
    B,
    jobs_in,
    policy,
    settle,
    supervisor_for,
    wait_for,
    where,
    world,
)

from actors.dispatcher import Dispatcher, DispatcherPhase, DispatcherState
from actors.fetch import FetchShipsState
from actors.jobs import JOBS, ShipInfo
from actors.travel import TravelState
from harness.crash import Crash, CrashingTransport, run_actor, stored_claims
from harness.fake_server import FakeServer
from runtime.control import AddRule, CancelActor, PauseActor, ResumeActor, StartActor
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore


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
        assert (await dispatcher.execute(AddRule(rule=STATION_B_RULE))).ok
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
        assert supervisor.get(first_id).policy.rules[0].do.start.kind == "station"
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
