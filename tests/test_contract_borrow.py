"""Contracts borrowing pool ships as buyers: the plan's request, and the Dispatcher lending and taking them back."""
import asyncio
from typing import Literal

import pytest
from support.allocation import quiet, start_pool
from support.contract_plan import plan, run, ship_info, world
from support.dispatcher import policy, supervisor_for, wait_for
from support.multi_ship import Hold, HoldState

from actors.contract import ContractState
from actors.contract_plan.loans import BORROW_WAIT
from actors.contract_plan.state import PlanPhase
from actors.dispatcher import Dispatcher
from actors.members import MembersControl
from harness.crash import assert_crash_safe
from runtime.control import AssignJob
from runtime.state import Status
from runtime.state.members import RoleNotLive
from runtime.store import StateStore


class LendableHoldState(HoldState):
    """A pool copy that may be lent at any time (like a trade round with an empty hold)."""
    kind: Literal["test_lendable_hold"] = "test_lendable_hold"

    def lendable(self) -> bool:
        return True


class LendableHold(Hold):
    State = LendableHoldState


def test_the_plan_asks_for_the_missing_holds_and_takes_only_what_it_asked():
    state = plan(contract_id="C1", phase=PlanPhase.BORROW, borrow_wanted=2, system="X1-TEST")
    assert state.ship_request().count == 2 and state.ship_request().system == "X1-TEST"
    assert state.offer_ships(["SHIP-1", "BUY-1", "MINER-1", "OTHER"]) == ["BUY-1", "MINER-1"]
    assert state.offered == ["BUY-1", "MINER-1"] and state.ship_request() is None
    assert plan(contract_id="C1", borrow_wanted=2).ship_request() is None  # only while in BORROW


async def test_without_a_lender_the_plan_goes_on_with_its_own_ship_after_the_wait():
    server = world(units=100)
    start = server.clock.now()
    final = await run(server, plan(contract_id="C1", borrow=2))
    assert final.status is Status.DONE and final.borrow_asked and final.borrowed == []
    assert server.clock.now() - start > BORROW_WAIT
    assert server.contracts["C1"].fulfilled


async def test_no_borrowing_when_the_own_hold_suffices():
    final = await run(world(units=30), plan(contract_id="C1", borrow=2))
    assert final.status is Status.DONE and final.borrow_asked and final.borrow_wanted == 0


async def test_borrowing_plan_is_crash_safe():
    await assert_crash_safe(lambda: world(units=100), lambda: plan(contract_id="C1", borrow=2))


async def test_the_dispatcher_lends_pool_ships_and_takes_them_back_when_the_contract_ends():
    server = world(units=100)
    server.add_ship("SHIP-2", "X1-TEST-A1")
    _patient(server.clock)
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        dispatcher = Dispatcher(supervisor, policy())
        await dispatcher.start()
        await quiet(supervisor, dispatcher)
        template = LendableHoldState().model_dump(mode="json")
        pool_id = await start_pool(dispatcher, ["BUY-1", "MINER-1", "SHIP-2"], template=template)
        await quiet(supervisor, dispatcher)
        result = await dispatcher.execute(AssignJob(ship="SHIP-1", job="contract",
                                                    params={"contract_id": "C1", "borrow": 2}))
        assert result.ok, result.error
        await wait_for(lambda: _ended(supervisor, result.actor_id), limit=200_000)
        await quiet(supervisor, dispatcher)
        [final] = [s for s in supervisor.store.load() if s.actor_id == result.actor_id]
        assert server.contracts["C1"].fulfilled and final.status is Status.DONE
        assert sorted(final.borrowed) == ["BUY-1", "MINER-1"]
        state = dispatcher._dispatcher_state()
        assert state.loans == {} and state.held == []
        assert sorted(supervisor.get(pool_id).ships) == ["BUY-1", "MINER-1", "SHIP-2"]


def _patient(clock) -> None:
    """FakeClock passes any wait in one loop turn; give the Dispatcher's lending (a few awaits) time within the
    plan's BORROW_WAIT, as real time does."""
    jump = clock.sleep

    async def sleep(seconds: float) -> None:
        for _ in range(300 if seconds >= BORROW_WAIT.total_seconds() / 2 else 0):
            await asyncio.sleep(0)
        await jump(seconds)
    clock.sleep = sleep


def _ended(supervisor, actor_id: str) -> bool:
    state = supervisor.get(actor_id)
    return state is None or state.finished


async def test_a_buyer_added_before_the_plan_builds_its_suppliers_buys_too_and_one_added_during_the_haul_joins_it():
    server = world(units=200)
    server.add_ship("SHIP-2", "X1-TEST-A1")
    fleet = {s: ship_info(s) for s in ("SHIP-1", "BUY-1", "SHIP-2")}
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        control = MembersControl(supervisor, lambda: fleet)
        state = plan(contract_id="C1", paused=True)
        supervisor.add(state)
        await control.add(state.actor_id, "buyer", ["BUY-1"])
        assert supervisor.get(state.actor_id).buyers == ["BUY-1"]
        await supervisor.resume(state.actor_id)
        await wait_for(lambda: isinstance(supervisor.get(state.actor_id).sub, ContractState))
        with pytest.raises(RoleNotLive):  # the suppliers are built: a buyer cannot leave any more
            await control.remove(state.actor_id, ships=["BUY-1"])
        await control.add(state.actor_id, "buyer", ["SHIP-2"])
        haul = supervisor.get(state.actor_id).sub
        assert {s.ship for s in haul.suppliers} == {"SHIP-1", "BUY-1", "SHIP-2"} and haul.holds["SHIP-2"] == 40
        final = await supervisor.wait(state.actor_id)
        assert final.status is Status.DONE and server.contracts["C1"].fulfilled
        for buyer in ("BUY-1", "SHIP-2"):
            assert f"POST /my/ships/{buyer}/purchase" in server.calls
