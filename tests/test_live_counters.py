"""Operation counters (params) include what unfinished batches did so far."""
from actors.build_gate.live import progress_of
from actors.build_gate.state import BuildGateState
from actors.operations import params_of
from actors.supply import DirectTradeSupplierState
from actors.supply.buy_state import BuyGoodState
from actors.supply_market.haul import SupplyHaulState
from actors.supply_market.state import SupplyPlanState


def test_supply_plan_params_follow_the_running_haul():
    plan = SupplyPlanState(ship="S-1", market="X1-T-A1", good="IRON", units=100)
    assert params_of(plan)["sold"] == 0
    plan.sub = SupplyHaulState(contract_id="c", market="X1-T-A1", good="IRON", units=100, suppliers=[])
    plan.sub.acquired, plan.sub.delivered, plan.sub.earned = 30, 30, 600
    plan.sub.diverted_done = {"op": 5}
    params = params_of(plan)
    assert (params["acquired"], params["delivered"], params["earned"], params["sold"]) == (30, 30, 600, 35)


def test_gate_counters_add_the_inflight_batches():
    gate = BuildGateState(ship="S-1", gate="X1-T-G1")
    gate.acquired, gate.spent = 10, 500
    gate.inflight = {"acquired": 20, "spent": 900, "supplied": 0}
    params = params_of(gate)
    assert (params["acquired"], params["spent"], params["supplied"]) == (30, 1400, 0)


def test_progress_of_reads_the_buy_node_of_a_running_batch():
    batch = DirectTradeSupplierState(ship="S-1", market="X1-T-M1", good="IRON", units=40)
    buy = BuyGoodState(ship="S-1", good="IRON", at="X1-T-M1", units=40)
    buy.spent, buy.start_held, buy.held = 700, 0, 35
    batch.sub = buy
    assert progress_of(batch) == {"acquired": 35, "supplied": 0, "spent": 700}
