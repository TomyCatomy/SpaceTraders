"""Multi-ship pools: copies running, failing and cancelled; removing ships."""
import pytest
from support.multi_ship import HAULERS, HoldState, control, copies, holders, pool, spin, supervisor_for

from actors.multi_ship import (
    AllocationError,
    NotAPool,
    NotEnoughShips,
    ShipNotHeld,
)
from runtime.leases import ship_lease
from runtime.state import Status


async def test_copies_run_once_and_the_pool_ends_when_all_have_ended():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), ships=["H1", "H2"])
        await spin()
        first = copies(supervisor, pool_id)["H1"].actor_id
        supervisor.nudge(first)
        await spin()
        s = pool(supervisor, pool_id)
        assert s.outcomes == {"H1": "DONE"} and s.idle() == ["H1"] and not s.finished  # not repeated
        assert holders(supervisor, "H1") == [pool_id]  # idle, still the pool's
        await pools.add_ships(pool_id, "H3")  # joins while H2 runs
        await spin()
        for copy in copies(supervisor, pool_id).values():
            supervisor.nudge(copy.actor_id)
        final = await supervisor.wait(pool_id)
        assert final.status is Status.DONE and final.completed == 3
        assert supervisor.leases.snapshot() == {} and supervisor.store.leases() == {}
        with pytest.raises(NotAPool):
            await pools.add_ships(pool_id, "H4")


async def test_a_failed_copy_fails_the_pool_once_every_copy_has_ended():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(fail=True), ships=["H1"])
        await spin()
        await pools.add_ships(pool_id, "H2")
        await spin()
        h1, h2 = copies(supervisor, pool_id)["H1"], copies(supervisor, pool_id)["H2"]
        supervisor.nudge(h1.actor_id)
        await spin()
        assert not pool(supervisor, pool_id).finished  # H2's copy still runs: not restarted, not ended
        await supervisor.cancel(h2.actor_id)
        final = await supervisor.wait(pool_id)
        assert final.status is Status.FAILED
        assert final.outcomes["H1"].startswith("FAILED") and "told to fail" in final.outcomes["H1"]
        assert final.outcomes["H2"].startswith("CANCELLED")
        assert supervisor.leases.snapshot() == {}


async def test_cancelling_the_pool_cancels_the_copies():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), ships=["H1", "H2"])
        await spin()
        await supervisor.cancel(pool_id)
        assert supervisor.leases.snapshot() == {}
        assert all(supervisor.store.get(c).status is Status.CANCELLED for c in supervisor.store.children_of(pool_id))
        with pytest.raises(NotAPool):
            await pools.add_ships(pool_id, "H3")


async def test_remove_ships_by_id_cancels_their_copies_and_frees_them_at_once():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2", "H3"])
        await spin()
        h2_copy = copies(supervisor, pool_id)["H2"].actor_id

        assert await pools.remove_ships(pool_id, "H2") == ["H2"]
        assert holders(supervisor, "H2") == []  # free on return
        assert supervisor.store.get(h2_copy).status is Status.CANCELLED
        other = pools.start(HoldState(), ships=["H2"])  # so it can go elsewhere right away
        await spin()
        assert pool(supervisor, pool_id).dropped == {}  # the pool saw the removed copy end
        assert pools.ships(pool_id) == ["H1", "H3"] and sorted(copies(supervisor, other)) == ["H2"]

        assert await pools.remove_ships(pool_id, ["H1", "H3"]) == ["H1", "H3"]
        final = await supervisor.wait(pool_id)  # nothing left: ends, DONE (removed copies do not count)
        assert final.status is Status.DONE and final.ships == [] and final.outcomes == {}
        assert sorted(supervisor.store.leases()) == [ship_lease("H2")]


async def test_erroneous_removes_raise_and_change_nothing():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2"])
        elsewhere = pools.start(HoldState(), ships=["H3"])
        await spin()
        for ships, error in [(["H3"], ShipNotHeld), (["NOPE"], ShipNotHeld), (["H1", "H3"], ShipNotHeld),
                             (["H1", "H1"], AllocationError)]:
            with pytest.raises(error):
                await pools.remove_ships(pool_id, ships)
        with pytest.raises(NotEnoughShips):
            await pools.remove_ship_count(pool_id, 3)
        for bad in (-1, 1.5, True):
            with pytest.raises(AllocationError):
                await pools.remove_ship_count(pool_id, bad)  # type: ignore[arg-type]
        with pytest.raises(AllocationError):  # only cyclical pools let a task finish
            await pools.remove_ships(pool_id, "H1", allow_finish_task=True)
        with pytest.raises(AllocationError):
            await pools.remove_ship_count(pool_id, 1, allow_finish_task=True)
        assert pools.ships(pool_id) == ["H1", "H2"] and pools.ships(elsewhere) == ["H3"]
        assert sorted(copies(supervisor, pool_id)) == ["H1", "H2"]
        assert await pools.remove_ship_count(pool_id, 0) == []


async def test_remove_by_count_returns_the_freed_ships_idle_first():
    async with supervisor_for() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(HoldState(), HAULERS, ships=["H1", "H2", "H3", "H4"])
        await spin()
        supervisor.nudge(copies(supervisor, pool_id)["H1"].actor_id)  # H1's copy ends: H1 idle
        await spin()
        assert pool(supervisor, pool_id).idle() == ["H1"]

        freed = await pools.remove_ship_count(pool_id, 2)
        assert freed == ["H1", "H4"]  # the idle one, then the newest
        assert all(holders(supervisor, s) == [] for s in freed)
        assert pools.ships(pool_id) == ["H2", "H3"]
        assert await pools.remove_ship_count(pool_id, 2) == ["H3", "H2"]
