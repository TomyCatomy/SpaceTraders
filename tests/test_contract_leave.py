"""A contract buyer may leave during the haul: it finishes the delivery it is on, then it is free."""
import pytest
from support.contract_plan import plan, ship_info, world
from support.dispatcher import supervisor_for, wait_for

from actors.contract import Batch, ContractState
from actors.contract.progress import _release_leaving
from actors.contract_plan import ContractPlanState
from actors.contract_plan.members import _leave
from actors.contract_plan.phase import PlanPhase
from actors.members import MembersControl
from actors.supply import DirectTradeSupplierState
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.state.members import RoleNotLive
from runtime.store import StateStore

D4 = "X1-TEST-D4"


def haul_with(*ships: str) -> ContractState:
    return ContractState(contract_id="C1", suppliers=[
        DirectTradeSupplierState(good="IRON_ORE", ship=s, market="X1-TEST-S1") for s in ships])


def test_an_idle_buyer_is_gone_at_once_and_a_busy_one_finishes_its_batch_first():
    haul = haul_with("SHIP-1", "BUY-1", "BUY-2")
    haul.batches = {"b1": Batch(supplier=1, good="IRON_ORE")}  # BUY-1 buys now
    assert _leave(haul, ["BUY-1", "BUY-2"]) == ["BUY-1"]
    assert (haul.leaving, haul.gone) == (["BUY-1"], ["BUY-2"])
    assert haul.out(1) and haul.out(2) and not haul.out(0)
    assert "ship:BUY-2" not in haul.claims() and {"ship:BUY-1", "ship:SHIP-1"} <= haul.claims()
    haul.batches.clear()  # its batch is over: the next planning step lets it go
    _release_leaving(haul)
    assert (haul.leaving, haul.gone) == ([], ["BUY-2", "BUY-1"]) and "ship:BUY-1" not in haul.claims()


def test_the_leaving_buyer_is_still_a_member_until_it_is_gone():
    state = plan(contract_id="C1", buyers=["BUY-1"])
    state.sub = haul_with("SHIP-1", "BUY-1")
    state.sub.batches = {"b1": Batch(supplier=1, good="IRON_ORE")}
    removal = state.remove_members(ships=["BUY-1"])
    assert (removal.removed, removal.finishing) == (["BUY-1"], ["BUY-1"]) and state.buyers == []
    assert [(m.ship, m.role) for m in state.members()] == [("SHIP-1", "command"), ("BUY-1", "buyer")]
    assert state.tree_claims() >= {"ship:SHIP-1", "ship:BUY-1"}
    with pytest.raises(RoleNotLive):
        state.remove_members(ships=["SHIP-1"])  # the command ship stays


async def test_a_buyer_leaves_the_running_haul_after_its_batch_and_the_contract_still_completes():
    server = world(units=200)
    fleet = {s: ship_info(s) for s in ("SHIP-1", "BUY-1")}
    async with supervisor_for(server, StateStore.in_memory()) as supervisor:
        control = MembersControl(supervisor, lambda: fleet)
        state = plan(contract_id="C1", buyers=["BUY-1"])
        supervisor.add(state)
        await wait_for(lambda: _buying(supervisor, state.actor_id, "BUY-1"))
        removal = await control.remove(state.actor_id, ships=["BUY-1"])
        assert removal.finishing == ["BUY-1"]
        await wait_for(lambda: "BUY-1" in supervisor.get(state.actor_id).sub.gone, limit=200_000)
        assert "ship:BUY-1" not in supervisor.get(state.actor_id).tree_claims()  # freed, the plan still hauls
        bought = server.calls.count("POST /my/ships/BUY-1/purchase")
        final = await supervisor.wait(state.actor_id)
        assert final.status is Status.DONE and server.contracts["C1"].fulfilled
        assert server.calls.count("POST /my/ships/BUY-1/purchase") == bought  # no new batch after it left
        assert server.ships["BUY-1"].cargo.get("IRON_ORE", 0) == 0  # nothing stranded in its hold
        assert supervisor.store.leases() == {}


def _buying(supervisor, actor_id: str, ship: str) -> bool:
    haul = supervisor.get(actor_id).sub
    return isinstance(haul, ContractState) and any(
        ship in haul.suppliers[info.supplier].ships() for info in haul.batches.values())


async def test_a_restart_in_the_middle_of_a_leave_keeps_it():
    server, store = world(units=200), StateStore.in_memory()
    fleet = {s: ship_info(s) for s in ("SHIP-1", "BUY-1")}
    state = plan(contract_id="C1", buyers=["BUY-1"])
    async with supervisor_for(server, store) as supervisor:
        supervisor.add(state)
        await wait_for(lambda: _buying(supervisor, state.actor_id, "BUY-1"))
        removal = await MembersControl(supervisor, lambda: fleet).remove(state.actor_id, ships=["BUY-1"])
        assert removal.finishing == ["BUY-1"]
    stored = store.get(state.actor_id)
    assert stored.sub.leaving == ["BUY-1"] and "ship:BUY-1" in store.leases()
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled
    assert store.leases() == {} and server.ships["BUY-1"].cargo.get("IRON_ORE", 0) == 0


def left_early() -> ContractPlanState:
    """A plan whose haul runs with BUY-1 already gone (an idle buyer removed before the first batch)."""
    state = plan(contract_id="C1", accepted=True, on_accepted=1_000, on_fulfilled=5_000, system="X1-TEST",
                 markets_read=True, sellers={"IRON_ORE": "X1-TEST-S1"}, borrow_asked=True)
    haul = haul_with("SHIP-1", "BUY-1")
    haul.gone = ["BUY-1"]
    state.sub, state.resume, state.phase = haul, PlanPhase.HAULED, PlanPhase.HAULED
    return state


@pytest.mark.slow
async def test_a_haul_with_a_buyer_gone_is_crash_safe():
    report = await assert_crash_safe(lambda: world(units=80, accepted=True), left_early)
    assert report.scenarios == report.expected_scenarios and report.reference_calls > 10


async def test_a_buyer_that_is_gone_buys_nothing_and_holds_no_lease():
    server, store = world(units=80, accepted=True), StateStore.in_memory()
    state = left_early()
    assert "ship:BUY-1" not in state.tree_claims()
    final, _ = await run_actor(server, store, state=state)
    assert final.status is Status.DONE and server.contracts["C1"].fulfilled
    assert "POST /my/ships/BUY-1/purchase" not in server.calls and "POST /my/ships/SHIP-1/purchase" in server.calls
