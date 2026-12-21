"""StopOperation with release: the ships end idle, never held by the cancelled job's outcome."""
from support.dispatcher import C, jobs_in, policy, settle, supervisor_for, wait_for, world

from actors.dispatcher import Dispatcher
from runtime.control import StartActor, StopOperation
from runtime.state import Status
from runtime.store import StateStore


async def test_stop_with_release_leaves_the_ship_idle():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy({"job": "station", "params": {"waypoint": C}}))
        await dispatcher.start()
        await wait_for(lambda: jobs_in(store))
        [job] = jobs_in(store)
        result = await dispatcher.execute(StopOperation(operation_id=job.actor_id, release=True))
        assert result.ok
        await settle(supervisor, dispatcher)
        assert store.get(job.actor_id).status is Status.CANCELLED
        [ship] = dispatcher.fleet_ships()
        assert ship["state"] != "held" and "SHIP-1" not in dispatcher._dispatcher_state().held
        assert ship["state"] == "idle" and ship["last_outcome"] is None


async def test_stop_without_release_holds_the_ship():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy({"job": "station", "params": {"waypoint": C}}))
        await dispatcher.start()
        await wait_for(lambda: jobs_in(store))
        [job] = jobs_in(store)
        assert (await dispatcher.execute(StopOperation(operation_id=job.actor_id))).ok
        await settle(supervisor, dispatcher)
        [ship] = dispatcher.fleet_ships()
        assert ship["state"] == "held" and len(jobs_in(store)) == 1


async def test_a_running_actor_without_an_operation_record_can_be_stopped():
    server = world(ships=1)
    store = StateStore.in_memory()
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        started = await dispatcher.execute(StartActor(state={"kind": "travel", "ship": "SHIP-1", "dest": C}))
        assert started.ok
        dispatcher._dispatcher_state().operations.pop(started.actor_id, None)  # no record, as a bare job may have
        result = await dispatcher.execute(StopOperation(operation_id=started.actor_id, release=True))
        assert result.ok, result.error
        assert supervisor.get(started.actor_id).status is Status.CANCELLED
