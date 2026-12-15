"""PlanContract: building suppliers, crash safety, and the contract jobs."""
import pytest
from support.contract_plan import plan, run, ship_info, world

from actors.contract import INFEASIBLE_COOLDOWN, ContractState
from actors.contract_plan import ContractPlanState, build_suppliers, contract_job
from actors.jobs import JOBS
from actors.supply import DirectTradeSupplierState
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from models.contracts.contract import ContractOrder
from runtime.state import Status


def test_build_suppliers_builds_one_per_buying_ship_and_good_with_a_seller():
    state = plan(buyers=["BUY-1"])
    state.deliveries = [ContractOrder(tradeSymbol=g, destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0) for g in ("IRON_ORE", "FOOD", "COPPER_ORE")]
    state.sellers = {"IRON_ORE": "X1-TEST-S1", "FOOD": "X1-TEST-S2"}  # COPPER_ORE: from extraction (no seller)
    suppliers = build_suppliers(state)
    assert [(type(s).__name__, s.good, s.ships()) for s in suppliers] == [
        ("DirectTradeSupplierState", "IRON_ORE", ["SHIP-1"]), ("DirectTradeSupplierState", "IRON_ORE", ["BUY-1"]),
        ("DirectTradeSupplierState", "FOOD", ["SHIP-1"]), ("DirectTradeSupplierState", "FOOD", ["BUY-1"])]
    assert suppliers[0].market == "X1-TEST-S1"
    ContractState(contract_id="C1", suppliers=suppliers)  # valid for FulfillContract


def test_ships_must_differ():
    with pytest.raises(ValueError, match="different ships"):
        plan(buyers=["SHIP-1"])
    with pytest.raises(ValueError, match="extraction must be"):
        plan(extraction="sometimes")


@pytest.mark.slow
@pytest.mark.parametrize("units,price_step", [(30, 0), (60, 1)])
async def test_plan_is_crash_safe(units, price_step):
    report = await assert_crash_safe(lambda: world(units=units, price_step=price_step),
                                     lambda: plan(contract_id="C1"))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 10


@pytest.mark.slow
async def test_negotiated_plan_is_crash_safe():
    def make_world() -> FakeServer:
        server = world(contract=False, status="IN_ORBIT", price_step=2)
        server.ships["SHIP-1"].cargo = {"IRON_ORE": 5}
        server.contract("NEW", ("IRON_ORE", "X1-TEST-D4", 50), offer=True)
        return server
    await assert_crash_safe(make_world, plan)


@pytest.mark.slow
async def test_plan_with_a_buyer_ship_is_crash_safe():
    # The haul is a called sub-actor that spawns the buyer's batches: resumed parents must not spawn them twice.
    report = await assert_crash_safe(lambda: world(units=60), lambda: plan(contract_id="C1", buyers=["BUY-1"]))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 10


def test_contract_job_is_registered_and_needs_a_hold():
    assert JOBS.get("contract").factory is contract_job
    assert contract_job(ship_info(cargo_capacity=0), {}) is None
    params = {"contract_id": "C1", "max_unit_price": 60, "negotiate": False, "buyers": ["BUY-1"],
              "extraction": "never"}
    assert contract_job(ship_info("BUY-1"), params) is None  # a buyer is not the hauler
    job = contract_job(ship_info(), params)
    assert (job.ship, job.contract_id, job.max_unit_price, job.negotiate) == ("SHIP-1", "C1", 60, False)
    assert (job.buyers, job.extraction) == (["BUY-1"], "never")
    assert contract_job(ship_info(), {}).extraction == "auto"
    assert {"ship:SHIP-1", "ship:BUY-1", "contract:C1"} <= job.tree_claims()
    assert "mine_contract" not in JOBS


async def test_contract_job_declines_for_a_while_after_an_infeasible_contract():
    server = world(good="GOLD_ORE")
    final = await run(server, contract_job(ship_info(), {}))
    assert final.status is Status.FAILED and "GOLD_ORE is not sold" in final.last_error
    assert contract_job(ship_info(), {}) is None  # any ship: the agent's one contract is the problem
    assert contract_job(ship_info("SHIP-2"), {"contract_id": "C1"}) is None
    assert contract_job(ship_info(), {"contract_id": "OTHER"}) is not None
    server.clock.advance(INFEASIBLE_COOLDOWN.total_seconds())
    assert contract_job(ship_info(), {}) is not None


def test_suppliers_round_trip_inside_the_plan():
    state = plan(contract_id="C1")
    state.sub = ContractState(contract_id="C1", suppliers=[
        DirectTradeSupplierState(good="IRON_ORE", ship="SHIP-1", market="X1-TEST-S1")], diverted=["OP"],
        leaving=["BUY-1"], gone=["BUY-2"])
    loaded = ContractPlanState.model_validate_json(state.model_dump_json())
    assert [type(s) for s in loaded.sub.suppliers] == [DirectTradeSupplierState]
    assert (loaded.sub.diverted, loaded.sub.leaving, loaded.sub.gone) == (["OP"], ["BUY-1"], ["BUY-2"])


def test_every_supplier_ship_starts_and_returns_where_its_trip_begins_and_sells_at_the_end():
    bought = plan(contract_id="C1", buyers=["BUY-1"])
    bought.sellers = {"IRON_ORE": "X1-TEST-S1"}
    bought.deliveries = [ContractOrder(tradeSymbol="IRON_ORE", destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                       unitsFulfilled=0)]
    traders = build_suppliers(bought)
    assert [t.ship for t in traders] == ["SHIP-1", "BUY-1"]
    for t in traders:  # the trip runs market -> contract: init gets there, reset comes back
        assert (t.init.kind, t.init.dest, t.reset.kind, t.reset.dest) == ("travel", "X1-TEST-S1", "travel",
                                                                          "X1-TEST-S1")
        assert t.terminate.kind == "sell_cargo"
