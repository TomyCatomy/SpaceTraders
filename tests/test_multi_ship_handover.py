"""Multi-ship pools: letting a copy finish its task, per-ship inits, reloads and crash safety."""
import asyncio

import pytest
from support.multi_ship import (
    HAULERS,
    HoldState,
    NoShipState,
    control,
    copies,
    cycle,
    holders,
    pool,
    spin,
    supervisor_for,
)

from actors.cyclical import CyclicalState, Prepare
from actors.multi_ship import (
    AllocationError,
    CyclicalMultiShipState,
    MultiShipState,
)
from actors.navigate import NavigateState
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def start_cycles(supervisor: Supervisor, ships: list[str], in_task: list[str]) -> str:
    """A cyclical pool on `ships`; the copies of `in_task` are moved past their init into their task."""
    pool_id = control(supervisor).start_cyclical(cycle(), HAULERS, ships=ships)
    await spin()
    for ship in in_task:
        supervisor.nudge(copies(supervisor, pool_id)[ship].actor_id)  # the init part ends; the task starts
    await spin()
    assert all(copies(supervisor, pool_id)[ship].in_task() is (ship in in_task) for ship in ships)
    return pool_id


async def test_allow_finish_task_lets_a_copy_in_its_task_finish_before_handing_over_the_ship():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = await start_cycles(supervisor, ["H1", "H2"], in_task=["H1"])
        copy = copies(supervisor, pool_id)["H1"]

        removal = asyncio.create_task(pools.remove_ships(pool_id, "H1", allow_finish_task=True))
        await spin()
        assert not removal.done()  # waits for the task
        assert pools.ships(pool_id) == ["H2"]  # out of the pool at once ...
        assert holders(supervisor, "H1") == [copy.actor_id]  # ... but its copy holds it until the task ends
        assert supervisor.get(copy.actor_id).stop_requested

        supervisor.nudge(copy.actor_id)  # the task ends
        assert await removal == ["H1"]
        final = supervisor.store.get(copy.actor_id)
        assert final.status is Status.DONE and final.ran_task
        assert holders(supervisor, "H1") == []


async def test_allow_finish_task_still_cancels_a_copy_that_is_not_in_its_task():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = await start_cycles(supervisor, ["H1", "H2"], in_task=["H2"])
        h1 = copies(supervisor, pool_id)["H1"].actor_id  # still in its init part
        h2 = copies(supervisor, pool_id)["H2"].actor_id  # in its task
        removal = asyncio.create_task(pools.remove_ships(pool_id, ["H1", "H2"], allow_finish_task=True))
        await spin()
        assert supervisor.store.get(h1).status is Status.CANCELLED and holders(supervisor, "H1") == []
        assert not removal.done() and holders(supervisor, "H2") == [h2]
        supervisor.nudge(h2)
        assert await removal == ["H1", "H2"]
        assert supervisor.store.get(h2).status is Status.DONE and holders(supervisor, "H2") == []


async def test_without_the_flag_a_copy_in_its_task_is_cancelled():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = await start_cycles(supervisor, ["H1"], in_task=["H1"])
        copy = copies(supervisor, pool_id)["H1"].actor_id
        assert await pools.remove_ships(pool_id, ["H1"]) == ["H1"]
        assert supervisor.store.get(copy).status is Status.CANCELLED
        assert holders(supervisor, "H1") == []


def task_only() -> CyclicalState:
    return CyclicalState(ship="", task=HoldState())


async def test_each_ship_of_a_cyclical_pool_can_have_its_own_init_actor():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start_cyclical(task_only(), ships=["H1", "H2"], inits={"H1": HoldState()})
        await spin()
        running = copies(supervisor, pool_id)
        h1, h2 = running["H1"], running["H2"]
        assert h1.prepare is Prepare.INIT and h1.init is not None and not h1.in_task()  # its own init runs first
        assert h1.sub.ship == "H1"  # the init got the ship
        assert h2.init is None and h2.in_task()  # no init of its own: straight to the task
        supervisor.nudge(h1.actor_id)
        await spin()
        assert supervisor.get(h1.actor_id).in_task()

        await pools.add_ships(pool_id, ["H3", "H4"], inits={"H4": HoldState()})
        await spin()
        running = copies(supervisor, pool_id)
        assert running["H3"].in_task() and running["H4"].prepare is Prepare.INIT and not running["H4"].in_task()
        assert sorted(pool(supervisor, pool_id).inits) == ["H1", "H4"]
        assert isinstance(supervisor.store.get(pool_id).inits["H4"], HoldState)  # stored and loaded by kind

        await pools.remove_ships(pool_id, "H4")
        assert sorted(pool(supervisor, pool_id).inits) == ["H1"]  # forgotten with the ship


async def test_erroneous_inits_raise_and_change_nothing():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        with pytest.raises(AllocationError):
            pools.start_cyclical(task_only(), ships=["H1"], inits={"H2": HoldState()})  # H2 is not being added
        with pytest.raises(AllocationError):
            pools.start_cyclical(task_only(), ships=["H1"], inits={"H1": "travel"})  # type: ignore[dict-item]
        with pytest.raises(AllocationError):
            pools.start_cyclical(task_only(), ships=["H1"], inits={"H1": NoShipState()})  # no actor for it
        assert holders(supervisor, "H1") == []

        plain = pools.start(HoldState(), ships=["H1"])
        cyclical = pools.start_cyclical(task_only(), ships=["H2"])
        await spin()
        with pytest.raises(AllocationError):
            await pools.add_ships(plain, "H3", inits={"H3": HoldState()})  # only cyclical pools take inits
        with pytest.raises(AllocationError):
            await pools.add_ships(cyclical, "H3", inits={"H4": HoldState()})
        assert pools.ships(plain) == ["H1"] and pools.ships(cyclical) == ["H2"] and holders(supervisor, "H3") == []


async def test_a_reloaded_pool_releases_copies_of_removed_ships_and_starts_missing_ones():
    store = StateStore.in_memory()
    async with supervisor_for(store) as supervisor:
        pool_id = control(supervisor).start(HoldState(), ships=["H1", "H2"])
        await spin()
        h1_copy = copies(supervisor, pool_id)["H1"].actor_id
    # As if the process died right after a remove of H1 and an add of H3 were saved, before anything else ran.
    saved = store.get(pool_id)
    del saved.running["H1"]
    saved.ships = ["H2", "H3"]
    saved.dropped = {h1_copy: False}
    store.save(saved)

    async with supervisor_for(store) as supervisor:
        supervisor.resume_all()
        await spin(200)
        assert store.get(h1_copy).status is Status.CANCELLED
        assert holders(supervisor, "H1") == []
        assert sorted(copies(supervisor, pool_id)) == ["H2", "H3"]
        s = pool(supervisor, pool_id)
        assert s.dropped == {} and s.ships == ["H2", "H3"]


async def test_a_reloaded_cyclical_pool_still_lets_a_removed_ships_task_finish():
    store = StateStore.in_memory()
    async with supervisor_for(store) as supervisor:
        pool_id = await start_cycles(supervisor, ["H1", "H2"], in_task=["H1"])
        h1_copy = copies(supervisor, pool_id)["H1"].actor_id
    saved = store.get(pool_id)  # as if it died right after `remove_ships(H1, allow_finish_task=True)` was saved
    del saved.running["H1"]
    saved.ships = ["H2"]
    saved.dropped = {h1_copy: True}
    store.save(saved)

    async with supervisor_for(store) as supervisor:
        supervisor.resume_all()
        await spin(200)
        assert holders(supervisor, "H1") == [h1_copy] and supervisor.get(h1_copy).stop_requested
        supervisor.nudge(h1_copy)
        final = await supervisor.wait(h1_copy)
        assert final.status is Status.DONE and final.ran_task
        await spin()
        assert holders(supervisor, "H1") == [] and pool(supervisor, pool_id).dropped == {}


def two_ship_world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_waypoint("X1-TEST-C3", 0, 50)
    server.add_ship("H1", "X1-TEST-A1")
    server.add_ship("H2", "X1-TEST-A1", status="IN_ORBIT")
    return server


async def test_a_pool_is_crash_safe():
    report = await assert_crash_safe(
        two_ship_world,
        lambda: MultiShipState(template=NavigateState(ship="", dest="X1-TEST-B2"), ships=["H1", "H2"]))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 0


async def test_a_cyclical_pool_with_a_personal_init_is_crash_safe():
    report = await assert_crash_safe(
        two_ship_world,
        lambda: CyclicalMultiShipState(template=CyclicalState(ship="", task=NavigateState(ship="", dest="X1-TEST-B2")),
                                       ships=["H1", "H2"], inits={"H1": NavigateState(ship="", dest="X1-TEST-C3")}))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 0
