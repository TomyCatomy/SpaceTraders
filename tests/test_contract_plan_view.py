"""A contract plan's operation view says what the contract is and what runs, also while its phase reads DIVERT."""
from support.contract import order, trader

from actors.contract import ContractState
from actors.contract.state import Batch
from actors.contract_plan import ContractPlanState
from actors.contract_plan.phase import PlanPhase
from actors.operations.record import Operation, OperationStatus, Origin
from actors.operations.views import detail
from models.contracts.contract import ContractOrder


def hauling_plan() -> ContractPlanState:
    haul: ContractState = order(trader("SHIP-1"), trader("SHIP-2"), remaining={"IRON_ORE": 7}, gone=["SHIP-3"])
    haul.batches = {"B1": Batch(supplier=0, good="IRON_ORE")}
    plan = ContractPlanState(actor_id="P1", ship="SHIP-1", contract_id="C1", buyers=["SHIP-2", "SHIP-3"],
                             borrowed=["SHIP-2"], phase=PlanPhase.DIVERT, accepted=True, on_accepted=1821,
                             on_fulfilled=6097, deliveries=[ContractOrder(tradeSymbol="IRON_ORE", unitsRequired=74,
                                                                           destinationSymbol="D4", unitsFulfilled=0)])
    plan.diversion.done = True
    plan.sub = haul
    return plan


def test_the_view_shows_the_contract_its_pay_and_the_buyers_while_the_phase_reads_divert():
    extra = hauling_plan().detail_extra()["contract"]
    assert extra["id"] == "C1" and extra["accepted"] and extra["stage"] == "hauling"
    assert extra["goods"] == [{"good": "IRON_ORE", "to": "D4", "required": 74, "delivered": 67}]
    assert extra["pay"] == {"on_accepted": 1821, "on_fulfilled": 6097, "earned": 0}
    assert {b["ship"]: (b["borrowed"], b["state"]) for b in extra["buyers"]} == {
        "SHIP-1": (False, "running a batch"), "SHIP-2": (True, "idle"), "SHIP-3": (False, "gone")}
    assert extra["haul"]["batches"] == 1


def test_the_operation_detail_carries_it():
    plan = hauling_plan()
    record = Operation.model_construct(id="O1", kind="contract", actor_kind="contract_plan", title="t", internal=False,
                                       status=OperationStatus.RUNNING, status_since=None, started_at=None,
                                       finished_at=None, outcome=None, origin=Origin(), labels=[], params={},
                                       history=[], members=[])
    out = detail(record, plan, [], [])
    assert out["contract"]["stage"] == "hauling" and out["phase"] == "DIVERT"
