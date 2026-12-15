"""The dispatcher assigning jobs: rules, freed ships, policy changes, cancelled and failed jobs."""
from support.dispatcher import FAR, STATION_B, A, B, C, jobs_in, policy, settle, supervisor_for, wait_for, where, world

from actors.dispatcher import Dispatcher, DispatcherPhase
from actors.jobs import JOBS
from actors.travel import TravelState
from runtime.control import CancelActor, SetPolicy, parse_command
from runtime.state import Status
from runtime.store import StateStore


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
        assert result.ok and result.state["policy"]["rules"][0]["do"]["start"]["params"] == {"waypoint": B}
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
