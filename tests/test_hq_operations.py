"""The operation read routes (GET /operations*), records kept by the dispatcher, restarts and crash safety."""
from support.allocation import HOLD
from support.dispatcher import STATION_B, B, jobs_in, policy, settle, supervisor_for, wait_for, world
from support.hq import running_hq
from test_dispatcher_control import DeadAfterCrash

import actors.stay  # noqa: F401  (registers the stay job)
from actors.dispatcher import Dispatcher, DispatcherState
from harness.crash import Crash
from harness.sampling import crash_points
from runtime.control import StartActor
from runtime.state import Status
from runtime.store import StateStore

STAY = {"kind": "stay", "ship": "SHIP-1", "at": B}


async def started(hq, state: dict) -> str:
    response = await hq.http.post("/actors", json=state)
    assert response.status_code == 201, response.text
    return response.json()["actor_id"]


async def parked(hq, operation_id: str) -> None:
    await wait_for(lambda: hq.dispatcher.operation(operation_id)["status"] == "waiting")


async def operation(hq, operation_id: str) -> dict:
    return (await hq.http.get(f"/operations/{operation_id}")).json()


async def test_kinds_are_listed_with_roles_and_limits():
    async with running_hq() as hq:
        kinds = {k["kind"]: k for k in (await hq.http.get("/operations/kinds")).json()}
        assert {"trade", "scout", "extraction", "contract", "gate", "explore", "survey", "station"} <= set(kinds)
        assert "purchase" in kinds
        assert "mine" not in kinds and kinds["trade"]["run_mode"] == "copies"
        assert kinds["gate"]["limits"] == [{"code": "limit_one_per_site", "per": "params.gate"}]
        assert kinds["contract"]["roles"]["command"] == {"min": 1, "max": 1, "live": False, "prerequisites": {}}
        internal = (await hq.http.get("/operations/kinds", params={"include": "internal"})).json()
        assert {"mine", "deliver"} <= {k["kind"] for k in internal}
        assert (await hq.http.get("/operations/kinds/extraction")).json()["roles"]["extractor"]["live"] is True
        assert (await hq.http.get("/operations/kinds/nope")).status_code == 404


async def test_an_operation_is_listed_the_moment_it_starts_and_follows_its_actor():
    async with running_hq() as hq:
        assert (await hq.http.get("/operations")).json() == []
        op_id = await started(hq, STAY)
        [listed] = (await hq.http.get("/operations")).json()
        assert listed["id"] == op_id and listed["kind"] == "station" and listed["origin"] == {"by": "operator",
                                                                                              "rule_id": None}
        await parked(hq, op_id)
        view = await operation(hq, op_id)
        assert view["waiting_on"]["reason"] == f"SHIP-1 kept at {B} until cancelled"
        assert view["ships"] == [{"ship": "SHIP-1", "role": "ship", "site": None, "lent": False}]
        assert view["params"]["at"] == B and view["title"] == "Station (SHIP-1)" and view["phase"] == "STAY"
        assert [h["event"] for h in view["history"]] == ["adopted"] and view["children"] == []  # not seen starting
        found = await hq.http.get("/operations", params={"ship": "SHIP-1", "status": "waiting"})
        assert found.json()[0]["id"] == op_id
        assert (await hq.http.get("/operations", params={"kind": "trade"})).json() == []
        assert (await hq.http.get("/operations", params={"ship": "SHIP-2"})).json() == []
        assert (await hq.http.get("/operations/nope")).status_code == 404


async def test_pause_resume_and_stop_show_in_the_status_and_the_outcome():
    async with running_hq() as hq:
        op_id = await started(hq, STAY)
        await parked(hq, op_id)
        assert (await hq.http.post(f"/actors/{op_id}/pause")).status_code == 200
        paused = await operation(hq, op_id)
        assert paused["status"] == "paused" and paused["history"][-1]["event"] == "paused"
        assert (await hq.http.post(f"/actors/{op_id}/resume")).status_code == 200
        await parked(hq, op_id)
        assert (await hq.http.post(f"/actors/{op_id}/cancel")).status_code == 200
        assert (await hq.http.get("/operations")).json() == []  # finished ones only on request
        [done] = (await hq.http.get("/operations", params={"finished": "true"})).json()
        assert done["status"] == "stopped" and done["outcome"]["status"] == "stopped" and done["finished_at"]
        view = await operation(hq, op_id)
        assert view["history"][-1]["event"] == "finished" and view["phase"] is None
        await hq.settle()  # a scan stores what it saw: the record is now finished for good
        stored = hq.supervisor.get(hq.dispatcher.actor_id).operations[op_id]
        assert stored.finished and stored.outcome.status.value == "stopped"


async def test_a_job_the_dispatcher_started_has_origin_rule_and_internal_actors_are_hidden():
    async with running_hq(policy=policy(STATION_B)) as hq:
        await hq.settle()
        listed = (await hq.http.get("/operations", params={"finished": "true"})).json()
        assert {o["origin"]["by"] for o in listed} == {"rule"} and len(listed) == 2
        assert {m["ship"] for o in listed for m in o["ships"]} == {"SHIP-1", "SHIP-2"}
        assert all(o["kind"] == "station" and o["status"] == "done" for o in listed)
        op_id = await started(hq, {"kind": "travel", "ship": "SHIP-1", "dest": "X1-TEST-A1"})
        await hq.settle()
        assert op_id not in {o["id"] for o in (await hq.http.get("/operations", params={"finished": "true"})).json()}
        internal = (await hq.http.get("/operations", params={"finished": "true", "include": "internal"})).json()
        assert {o["id"]: o["kind"] for o in internal}[op_id] == "travel"


async def test_records_survive_a_restart_and_old_states_are_backfilled():
    server, store = world(ships=2), StateStore.in_memory()
    async with running_hq(server, policy(STATION_B), store=store) as hq:
        await hq.settle()
        live = await started(hq, STAY | {"ship": "SHIP-2"})  # a running operation
        await parked(hq, live)
        finished_ids = {o["id"] for o in hq.dispatcher.operations(finished=True)} - {live}
        dispatcher_id = hq.dispatcher.actor_id
    stored = store.get(dispatcher_id)
    assert set(stored.operations) >= finished_ids and all(stored.operations[i].finished for i in finished_ids)
    before = {k: v.model_dump(mode="json") for k, v in stored.operations.items()}

    # An old stored dispatcher state has no records at all: the next start backfills them from the stored actors.
    old = stored.model_copy(update={"operations": {}, "operations_cursor": None})
    store.save(old)
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await wait_for(lambda: supervisor.get(dispatcher_id).operations_cursor is not None)
        assert {o["id"] for o in dispatcher.operations(finished=True, internal=True)} >= finished_ids | {live}
        again = supervisor.get(dispatcher_id).operations
        assert set(again) == set(before) | {live} and all(again[i].finished for i in finished_ids)
        assert again[live].history[0].event == "adopted" and not again[live].finished
        assert all(again[i].history[0].event == "adopted" for i in finished_ids)


async def test_restart_keeps_records_and_does_not_duplicate_them():
    server, store = world(ships=1), StateStore.in_memory()
    for _ in range(2):  # the second start finds the first one's records and changes nothing
        async with supervisor_for(server, store) as supervisor:
            dispatcher = Dispatcher(supervisor, policy(STATION_B))
            await dispatcher.start()
            await settle(supervisor, dispatcher)
            records = supervisor.get(dispatcher.actor_id).operations
            assert len(records) == 1 and next(iter(records.values())).history[0].event == "started"
            assert [h.event for h in next(iter(records.values())).history] == ["started", "finished"]


async def run_dispatcher(server, store, crash_at: int | None = None, mode: str = "before") -> int:
    transport = DeadAfterCrash(server, crash_at, mode)
    async with supervisor_for(server, store, transport) as supervisor:
        dispatcher = Dispatcher(supervisor, policy(STATION_B))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
    return transport.count


async def test_records_are_crash_safe():
    """Crash around requests: after the restart every job has exactly one record, finished, started once."""
    calls = await run_dispatcher(world(ships=2), StateStore.in_memory())
    for mode in ("before", "after"):
        for crash_at in crash_points(calls, mode):
            server, store = world(ships=2), StateStore.in_memory()
            try:
                await run_dispatcher(server, store, crash_at, mode)
            except Crash:
                pass
            await run_dispatcher(server, store)
            [dispatcher] = jobs_in(store, "dispatcher")
            jobs = jobs_in(store)
            records = dispatcher.operations
            where = f"crash {mode} request {crash_at}"
            assert sorted(records) == sorted(j.actor_id for j in jobs), where
            assert all(r.finished and r.kind == "station" and r.status.value == "done" for r in records.values()), where
            assert all(j.status is Status.DONE for j in jobs), where
            assert all([h.event for h in r.history].count("finished") == 1 for r in records.values()), where


async def test_start_actor_command_gets_a_record():
    server, store = world(ships=1), StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        result = await dispatcher.execute(StartActor(state=STAY))
        await wait_for(lambda: result.actor_id in supervisor.get(dispatcher.actor_id).operations)
        assert isinstance(supervisor.get(dispatcher.actor_id), DispatcherState)
        assert dispatcher.operation(result.actor_id)["origin"]["by"] == "operator"


async def test_a_pool_is_one_operation_whose_ships_are_read_live():
    async with running_hq() as hq:
        response = await hq.http.post("/pools", json={"template": HOLD, "ships": ["SHIP-1"]})
        pool_id = response.json()["actor_id"]
        await wait_for(lambda: (hq.dispatcher.operation(pool_id) or {}).get("ships"))
        view = await operation(hq, pool_id)
        assert view["actor_kind"] == "multi_ship" and view["kind"] == "test_pool_hold" and view["internal"]
        assert [m["ship"] for m in view["ships"]] == ["SHIP-1"] and view["phase"] == "RUN"
        await hq.http.post(f"/pools/{pool_id}/ships", json={"ships": ["SHIP-2"]})
        assert [m["ship"] for m in (await operation(hq, pool_id))["ships"]] == ["SHIP-1", "SHIP-2"]
        assert pool_id not in {o["id"] for o in (await hq.http.get("/operations")).json()}  # internal kind
