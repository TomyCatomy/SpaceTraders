"""Pools and loans: a pool waits for its lent ships, takes them back, and reruns copies that ended out of work."""
from support.allocation import pool_control, quiet, start_pool
from support.dispatcher import policy, supervisor_for, wait_for, world
from support.multi_ship import control, copies, pool, spin
from support.multi_ship import supervisor_for as pool_supervisor
from support.pool_loans import WORK_FROM, BorrowerState, ChoreState, LoanHoldState

from actors.dispatcher import Dispatcher
from actors.multi_ship import NO_WORK_RERUN, MultiShipState
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore

LOAN_HOLD = LoanHoldState().model_dump(mode="json")


async def test_a_pool_with_a_ship_on_loan_waits_for_it_and_runs_a_copy_on_it_again():
    async with pool_supervisor() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(LoanHoldState(), ships=["H1", "H2"])
        await spin()
        await pools.remove_ships(pool_id, ["H1"], lend=True, wait=False)
        supervisor.nudge(copies(supervisor, pool_id)["H2"].actor_id)  # the last copy ends
        await spin()
        s = pool(supervisor, pool_id)
        assert not s.finished and s.lent == ["H1"] and s.idle() == ["H2"]
        await pools.add_ships(pool_id, ["H1"])  # given back
        await spin()
        assert pool(supervisor, pool_id).lent == [] and list(copies(supervisor, pool_id)) == ["H1"]
        supervisor.nudge(copies(supervisor, pool_id)["H1"].actor_id)
        final = await supervisor.wait(pool_id)
        assert final.status is Status.DONE and final.completed == 2  # H2, then H1 back from its loan


async def test_a_pool_given_up_on_its_lent_ship_ends():
    async with pool_supervisor() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(LoanHoldState(), ships=["H1", "H2"])
        await spin()
        await pools.remove_ships(pool_id, ["H1"], lend=True, wait=False)
        supervisor.nudge(copies(supervisor, pool_id)["H2"].actor_id)
        await spin()
        assert not pool(supervisor, pool_id).finished
        await pools.unlend(pool_id, ["H1"])
        final = await supervisor.wait(pool_id)
        assert final.status is Status.DONE and final.lent == []


async def test_a_copy_out_of_work_runs_again_after_a_while_and_is_lendable_meanwhile():
    async with pool_supervisor() as supervisor:
        pools = control(supervisor)
        pool_id = pools.start(LoanHoldState(idle=True), ships=["H1"])
        await spin()
        first = copies(supervisor, pool_id)["H1"].actor_id
        ended_at = supervisor.ctx.clock.now()
        supervisor.nudge(first)
        await wait_for(lambda: getattr(copies(supervisor, pool_id).get("H1"), "actor_id", first) != first)
        s = pool(supervisor, pool_id)
        assert copies(supervisor, pool_id)["H1"].actor_id != first and not s.finished and s.reruns == {}
        assert supervisor.ctx.clock.now() >= ended_at + NO_WORK_RERUN
        await pools.remove_ships(pool_id, ["H1"])  # the only way out for a pool whose copies keep finding no work
        assert (await supervisor.wait(pool_id)).status is Status.DONE


def chore_world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("H1", "X1-TEST-A1")
    server.add_ship("H2", "X1-TEST-A1")
    return server


async def test_a_pool_rerunning_copies_out_of_work_is_crash_safe():
    report = await assert_crash_safe(chore_world, lambda: MultiShipState(template=ChoreState(), ships=["H1", "H2"]))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 0


async def test_the_rerun_did_the_work_after_the_first_copy_found_none():
    server = chore_world()
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        state = MultiShipState(template=ChoreState(), ships=["H1"])
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
        assert final.status is Status.DONE and final.completed == 2 and final.reruns == {}
        assert server.clock.now() >= WORK_FROM and [f[:2] for f in server.flights] == [("H1", "X1-TEST-B2")]


async def test_ships_lent_from_a_pool_whose_last_copy_ended_come_back_to_it_and_work():
    """The live bug: 3 of 4 trade shuttles lent out, the last copy ended on its own; the pool must wait for them."""
    server = world(ships=4)
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        ships = ["SHIP-1", "SHIP-2", "SHIP-3", "SHIP-4"]
        pool_id = await start_pool(dispatcher, ships, template=LOAN_HOLD)
        await quiet(supervisor, dispatcher)
        borrower = BorrowerState(want=3)
        supervisor.add(borrower)
        await wait_for(lambda: supervisor.get(borrower.actor_id).borrowed, limit=50_000)
        lent = supervisor.get(borrower.actor_id).borrowed
        [kept] = list(copies(supervisor, pool_id))  # never the last running copy
        assert sorted(pool(supervisor, pool_id).lent) == sorted(lent) and kept not in lent
        supervisor.nudge(copies(supervisor, pool_id)[kept].actor_id)  # it ends on its own (no paying route)
        await quiet(supervisor, dispatcher)
        assert not pool(supervisor, pool_id).finished  # waits for its loans
        for _ in range(2):  # HOLD, then END: the borrower ends
            supervisor.nudge(borrower.actor_id)
            await spin()
        await wait_for(lambda: not pool(supervisor, pool_id).lent, limit=50_000)
        await quiet(supervisor, dispatcher)
        s = pool(supervisor, pool_id)
        assert sorted(s.ships) == ships and sorted(copies(supervisor, pool_id)) == sorted(lent)
        assert dispatcher._dispatcher_state().loans == {} and dispatcher._dispatcher_state().held == []
        for copy in copies(supervisor, pool_id).values():
            supervisor.nudge(copy.actor_id)
        assert (await supervisor.wait(pool_id)).status is Status.DONE


async def test_at_start_a_pool_stops_waiting_for_ships_no_loan_holds():
    store, server = StateStore.in_memory(), world(ships=2)
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        pool_id = await start_pool(dispatcher, ["SHIP-1", "SHIP-2"], template=LOAN_HOLD)
        await quiet(supervisor, dispatcher)
        # As if a crash lost the loan record of a ship given back, or the borrower had it otherwise.
        await pool_control(dispatcher).remove_ships(pool_id, ["SHIP-1"], lend=True, wait=False)
        assert pool(supervisor, pool_id).lent == ["SHIP-1"]
    async with supervisor_for(server, store) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        assert pool(supervisor, pool_id).lent == [] and not pool(supervisor, pool_id).finished
