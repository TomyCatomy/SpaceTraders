"""PlanContract: building suppliers, crash safety, and the contract jobs."""
import pytest
from support.contract_plan import ASTEROID, plan, run, ship_info, sql_cache, world

from actors.contract import INFEASIBLE_COOLDOWN, ContractState
from actors.contract_plan import ContractPlanState, build_suppliers, contract_job, mine_contract_job
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.multi_step import MultiStepSupplierState
from actors.supply import DirectTradeSupplierState
from harness.crash import assert_crash_safe
from harness.fake_server import FakeServer
from runtime.state import Status


def test_build_suppliers():
    state = plan(buyers=["BUY-1"], miners=["MINER-1", "MINER-2"], haulers=["HAUL-1"])
    from models.contracts.contract import ContractOrder
    state.deliveries = [ContractOrder(tradeSymbol=g, destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0) for g in ("IRON_ORE", "FOOD", "COPPER_ORE")]
    state.sellers = {"IRON_ORE": "X1-TEST-S1", "FOOD": "X1-TEST-S2"}
    state.mines = {"COPPER_ORE": ASTEROID}
    suppliers = build_suppliers(state)
    assert [(type(s).__name__, s.good, s.ships()) for s in suppliers] == [
        ("DirectTradeSupplierState", "IRON_ORE", ["SHIP-1"]), ("DirectTradeSupplierState", "IRON_ORE", ["BUY-1"]),
        ("DirectTradeSupplierState", "FOOD", ["SHIP-1"]), ("DirectTradeSupplierState", "FOOD", ["BUY-1"]),
        ("MultiStepSupplierState", "COPPER_ORE", ["MINER-1", "MINER-2", "HAUL-1"])]
    assert suppliers[0].market == "X1-TEST-S1" and suppliers[-1].meet == [ASTEROID]
    ContractState(contract_id="C1", suppliers=suppliers)  # valid for FulfillContract


def test_ships_must_differ():
    with pytest.raises(ValueError, match="different ships"):
        plan(buyers=["SHIP-1"])
    with pytest.raises(ValueError, match="different ships"):
        plan(buyers=["X"], miners=["X"])
    plan(miners=["SHIP-1"], haulers=["H"])  # the ship itself may mine or haul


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


@pytest.mark.slow
async def test_mining_plan_is_crash_safe_with_the_cache():
    await assert_crash_safe(lambda: world(good="COPPER_ORE", units=20),
                            lambda: plan(contract_id="C1", miners=["MINER-1"]), cache=sql_cache)


def test_contract_job_is_registered_and_needs_a_hold():
    assert JOBS.get("contract").factory is contract_job
    assert contract_job(ship_info(cargo_capacity=0), {}) is None
    params = {"contract_id": "C1", "max_unit_price": 60, "negotiate": False, "buyers": ["BUY-1"],
              "miners": ["MINER-1"]}
    assert contract_job(ship_info("BUY-1"), params) is None  # a buyer or miner is not the hauler
    job = contract_job(ship_info(), params)
    assert (job.ship, job.contract_id, job.max_unit_price, job.negotiate) == ("SHIP-1", "C1", 60, False)
    assert (job.buyers, job.miners) == (["BUY-1"], ["MINER-1"])
    assert {"ship:SHIP-1", "ship:BUY-1", "ship:MINER-1", "contract:C1"} <= job.tree_claims()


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
    state.deliveries = []
    mined = plan(miners=["MINER-1"], haulers=["HAUL-1"])
    mined.mines = {"COPPER_ORE": ASTEROID}
    from models.contracts.contract import ContractOrder
    mined.deliveries = [ContractOrder(tradeSymbol="COPPER_ORE", destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0)]
    suppliers = [DirectTradeSupplierState(good="IRON_ORE", ship="SHIP-1", market="X1-TEST-S1"),
                 *build_suppliers(mined)]
    state.sub = ContractState(contract_id="C1", suppliers=suppliers)
    loaded = ContractPlanState.model_validate_json(state.model_dump_json())
    assert [type(s) for s in loaded.sub.suppliers] == [DirectTradeSupplierState, MultiStepSupplierState]
    assert loaded.sub.suppliers[1].steps[0][0].task.kind == "acquire_mine"


def test_every_supplier_ship_starts_and_returns_where_its_trip_begins_and_sells_at_the_end():
    bought = plan(contract_id="C1", buyers=["BUY-1"])
    bought.sellers = {"IRON_ORE": "X1-TEST-S1"}
    from models.contracts.contract import ContractOrder
    bought.deliveries = [ContractOrder(tradeSymbol="IRON_ORE", destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                       unitsFulfilled=0)]
    traders = build_suppliers(bought)
    assert [t.ship for t in traders] == ["SHIP-1", "BUY-1"]
    for t in traders:  # the trip runs market -> contract: init gets there, reset comes back
        assert (t.init.kind, t.init.dest, t.reset.kind, t.reset.dest) == ("travel", "X1-TEST-S1", "travel",
                                                                          "X1-TEST-S1")
        assert t.terminate.kind == "sell_cargo"
    mined = plan(miners=["MINER-1"], haulers=["HAUL-1"])
    mined.mines = {"COPPER_ORE": ASTEROID}
    mined.deliveries = [ContractOrder(tradeSymbol="COPPER_ORE", destinationSymbol="X1-TEST-D4", unitsRequired=10,
                                      unitsFulfilled=0)]
    line = build_suppliers(mined)[0]
    legs = [leg for step in line.steps for leg in step]
    assert [leg.ship for leg in legs] == ["MINER-1", "HAUL-1"]
    for leg in legs:  # miners and haulers both start their trip at the asteroid
        assert (leg.init.dest, leg.reset.dest, leg.terminate.kind) == (ASTEROID, ASTEROID, "sell_cargo")


async def test_mined_goods_with_haulers():
    server = world(good="COPPER_ORE", units=20)
    server.add_ship("HAUL-1", "X1-TEST-A1")
    final = await run(server, plan(contract_id="C1", miners=["MINER-1"], haulers=["HAUL-1"]))
    assert final.status is Status.DONE, final.last_error
    assert "POST /my/ships/MINER-1/transfer" in server.calls and final.delivered == 20
    assert server.snapshot()["contracts"]["C1"] == (True, True, [20])


async def test_prefer_mining_mines_a_good_a_market_sells():
    server = world(units=8)
    final = await run(server, plan(contract_id="C1", miners=["MINER-1"], prefer_mining=True))
    assert final.status is Status.DONE, final.last_error
    assert final.mines == {"IRON_ORE": ASTEROID} and final.sellers == {}


def miner_info(symbol: str, mounts: list[str], cargo: int = 8, fuel: int = 100) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="EXCAVATOR", frame="FRAME_DRONE", system="X1-TEST", waypoint=ASTEROID,
                    nav_status="IN_ORBIT", fuel_capacity=fuel, cargo_capacity=cargo, mounts=mounts)


def test_mine_contract_job_starts_only_with_enough_idle_miners_and_haulers():
    laser = "MOUNT_MINING_LASER_I"
    ships = {s.symbol: s for s in (miner_info("M1", [laser]), miner_info("M2", [laser]),
                                   miner_info("H1", [], cargo=40, fuel=400), miner_info("P1", [], cargo=0, fuel=0))}
    context = JobContext(now=FakeServer().clock.now(), idle_ships=ships)
    job = JOBS.get("mine_contract")
    built = job.build(ships["M2"], {"miners": 2, "haulers": 1, "contract_id": "C1"}, context)
    assert isinstance(built, ContractPlanState)
    assert (built.ship, built.miners, built.haulers, built.prefer_mining, built.negotiate) == (
        "H1", ["M1", "M2"], ["H1"], True, False)
    assert job.build(ships["P1"], {}, context) is None  # a probe is neither
    assert job.build(ships["M1"], {"miners": 3}, context) is None  # not enough idle miners
    solo = job.build(ships["M1"], {"haulers": 0}, context)
    assert (solo.ship, solo.miners, solo.haulers) == ("M1", ["M1"], [])  # the miner delivers itself
    busy = JobContext(now=context.now, idle_ships=ships, running_states=lambda: [plan()])
    assert job.build(ships["M1"], {}, busy) is None  # one contract at a time
    leased = JobContext(now=context.now, idle_ships=ships, leases={"contract:C1": ["x"]})
    assert mine_contract_job(ships["M1"], {"contract_id": "C1"}, leased) is None
