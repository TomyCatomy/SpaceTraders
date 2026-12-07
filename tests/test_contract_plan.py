from datetime import timedelta

import pytest

import actors.contract.state as contract_state
from actors.contract import INFEASIBLE_COOLDOWN, ContractState
from actors.contract_plan import ContractPlanState, build_suppliers, contract_job, mine_contract_job
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.multi_step import MultiStepSupplierState
from actors.supply import DirectTradeSupplierState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"
CONTRACT = "/my/contracts/C1"
MARKETS = ["X1-TEST-A1", "X1-TEST-D4", "X1-TEST-S1", "X1-TEST-S2"]
READ_MARKETS = ["GET " + WAYPOINTS, *(f"GET {WAYPOINTS}/{m}/market" for m in MARKETS)]
ASTEROID = "X1-TEST-B9"


def world(units: int = 30, accepted: bool = False, contract: bool = True, price_step: int = 0, credits: int = 100_000,
          status: str = "DOCKED", good: str = "IRON_ORE") -> FakeServer:
    """
    A1 (start) -- S1 (30, 0) exports IRON_ORE at 40 -- D4 (60, 0) wants it. S2 (0, 50) exchanges IRON_ORE at 30
    (a longer trip; its price is not visible from afar) and imports GOLD_ORE. B9 (40, 30) is an asteroid with common
    metal deposits (IRON_ORE, COPPER_ORE; no market). The hauler SHIP-1 (40-unit hold) is at A1, with BUY-1 and
    MINER-1 (a mining laser) beside it.
    """
    server = FakeServer(credits=credits)
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-S1", 30, 0)
    server.add_waypoint("X1-TEST-S2", 0, 50)
    server.add_waypoint("X1-TEST-D4", 60, 0)
    server.add_asteroid(ASTEROID, 40, 30, deposits=["COPPER_ORE", "COPPER_ORE", "COPPER_ORE", "IRON_ORE"])
    server.add_good("X1-TEST-S1", "IRON_ORE", "EXPORT", price=40, volume=15, price_step=price_step)
    server.add_good("X1-TEST-S2", "IRON_ORE", "EXCHANGE", price=30, volume=15, price_step=price_step)
    server.add_good("X1-TEST-D4", "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_good("X1-TEST-D4", "COPPER_ORE", "IMPORT", price=90, volume=15)
    server.add_good("X1-TEST-S2", "GOLD_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status)
    server.add_ship("BUY-1", "X1-TEST-A1")
    server.add_ship("MINER-1", "X1-TEST-A1", mounts=["MOUNT_MINING_LASER_I"])
    if contract:
        server.contract("C1", (good, "X1-TEST-D4", units), accepted=accepted)
    return server


@pytest.fixture(autouse=True)
def forget_infeasible():
    contract_state._INFEASIBLE.clear()
    yield
    contract_state._INFEASIBLE.clear()


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def plan(**kwargs) -> ContractPlanState:
    return ContractPlanState(ship="SHIP-1", **kwargs)


async def run(server: FakeServer, state: ContractPlanState) -> ContractPlanState:
    final, calls = await run_actor(server, StateStore.in_memory(), state)
    assert calls == len(server.calls)
    return final


async def test_reads_the_markets_accepts_and_hauls_from_the_nearest_seller():
    server = world()
    final = await run(server, plan(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    assert server.calls[:len(READ_MARKETS) + 3] == ["GET " + SHIP, "GET " + CONTRACT, *READ_MARKETS,
                                                     "POST " + CONTRACT + "/accept"]
    assert final.sellers == {"IRON_ORE": "X1-TEST-S1"} and final.mines == {}
    assert (final.delivered, final.acquired, final.earned) == (30, 30, 1_000 + 5_000)
    snap = server.snapshot()
    assert snap["credits"] == 100_000 + 1_000 - 30 * 40 + 5_000
    assert snap["contracts"] == {"C1": (True, True, [30])}


async def test_finds_its_contract_when_none_is_given():
    server = world(accepted=True)
    server.contract("OLD", ("IRON_ORE", "X1-TEST-D4", 5), fulfilled=True, accepted=True)
    server.contract("LATE", ("IRON_ORE", "X1-TEST-D4", 5), deadline_to_accept=server.clock.now() - timedelta(1))
    final = await run(server, plan())
    assert final.status is Status.DONE, final.last_error
    assert final.contract_id == "C1" and not final.negotiated
    assert "POST " + CONTRACT + "/accept" not in server.calls  # already accepted
    assert server.calls[:2] == ["GET " + SHIP, "GET /my/contracts"]


async def test_prefers_an_accepted_contract():
    server = world(contract=False)
    server.contract("OFFER", ("IRON_ORE", "X1-TEST-D4", 5))
    server.contract("TAKEN", ("IRON_ORE", "X1-TEST-D4", 5), accepted=True)
    final = await run(server, plan())
    assert final.contract_id == "TAKEN" and final.status is Status.DONE


async def test_negotiates_a_contract_when_there_is_none():
    server = world(contract=False, status="IN_ORBIT")
    server.contract("NEW", ("IRON_ORE", "X1-TEST-D4", 10), offer=True)
    final = await run(server, plan())
    assert final.status is Status.DONE, final.last_error
    assert final.contract_id == "NEW" and final.negotiated
    assert server.calls[:4] == ["GET " + SHIP, "GET /my/contracts", "POST " + SHIP + "/dock",
                                "POST " + SHIP + "/negotiate/contract"]
    assert server.snapshot()["contracts"] == {"NEW": (True, True, [10])}


async def test_no_contract_and_no_negotiating_fails_and_declines():
    server = world(contract=False)
    final = await run(server, plan(negotiate=False))
    assert final.status is Status.FAILED and "negotiating is off" in final.last_error
    assert contract_job(ship_info(), {"negotiate": False}) is None


async def test_a_good_not_sold_fails_before_accepting_without_miners():
    server = world(good="GOLD_ORE")  # S2 only imports it
    final = await run(server, plan(contract_id="C1"))
    assert final.status is Status.FAILED and final.failed_permanently and final.failures == 1
    assert "GOLD_ORE is not sold in X1-TEST" in final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT, *READ_MARKETS]
    assert server.snapshot()["contracts"]["C1"] == (False, False, [0])


async def test_a_good_no_asteroid_is_known_to_hold_fails_before_accepting():
    server = world(good="GOLD_ORE")  # B9's traits suggest common metals only
    final = await run(server, plan(contract_id="C1", miners=["MINER-1"]))
    assert final.status is Status.FAILED and "no asteroid there is known to hold it" in final.last_error
    assert server.snapshot()["contracts"]["C1"] == (False, False, [0])


async def test_a_good_no_market_sells_is_mined():
    server = world(good="COPPER_ORE", units=20)
    final = await run(server, plan(contract_id="C1", miners=["MINER-1"]))
    assert final.status is Status.DONE, final.last_error
    assert final.mines == {"COPPER_ORE": ASTEROID} and final.sellers == {}
    assert final.delivered == 20 and "POST /my/ships/MINER-1/extract" in server.calls
    assert server.snapshot()["contracts"]["C1"] == (True, True, [20])


async def test_buyer_ships_buy_beside_the_ship():
    server = world(units=60)
    final = await run(server, plan(contract_id="C1", buyers=["BUY-1"]))
    assert final.status is Status.DONE, final.last_error
    assert final.delivered == final.acquired == 60
    assert "POST /my/ships/BUY-1/purchase" in server.calls and "POST /my/ships/SHIP-1/purchase" in server.calls
    assert server.snapshot()["contracts"]["C1"] == (True, True, [60])


async def test_cheapest_visible_price_wins_over_distance():
    server = world()
    server.add_ship("PROBE-1", "X1-TEST-S1", fuel=0, fuel_capacity=0)  # our ships make both prices visible
    server.add_ship("PROBE-2", "X1-TEST-S2", fuel=0, fuel_capacity=0)
    final = await run(server, plan(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    assert final.sellers == {"IRON_ORE": "X1-TEST-S2"}
    assert server.snapshot()["credits"] == 100_000 + 1_000 - 30 * 30 + 5_000


async def test_recent_cached_prices_pick_the_cheapest_seller():
    from actors.fetch import FetchMarketState
    server, store = world(), StateStore.in_memory()
    probe = server.add_ship("PROBE-1", "X1-TEST-S2", fuel=0, fuel_capacity=0)
    await run_actor(server, store, FetchMarketState(system="X1-TEST", waypoint="X1-TEST-S2"), cache=sql_cache)
    del server.ships[probe.symbol]
    final, _ = await run_actor(server, store, plan(contract_id="C1"), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.prices_seen == {"X1-TEST-S2": {"IRON_ORE": 30}} and final.sellers == {"IRON_ORE": "X1-TEST-S2"}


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


# --- crash safety --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("units,price_step", [(30, 0), (60, 1)])
async def test_plan_is_crash_safe(units, price_step):
    report = await assert_crash_safe(lambda: world(units=units, price_step=price_step),
                                     lambda: plan(contract_id="C1"))
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_negotiated_plan_is_crash_safe():
    def make_world() -> FakeServer:
        server = world(contract=False, status="IN_ORBIT", price_step=2)
        server.ships["SHIP-1"].cargo = {"IRON_ORE": 5}
        server.contract("NEW", ("IRON_ORE", "X1-TEST-D4", 50), offer=True)
        return server
    await assert_crash_safe(make_world, plan)


async def test_plan_with_a_buyer_ship_is_crash_safe():
    # The haul is a called sub-actor that spawns the buyer's batches: resumed parents must not spawn them twice.
    report = await assert_crash_safe(lambda: world(units=60), lambda: plan(contract_id="C1", buyers=["BUY-1"]))
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_mining_plan_is_crash_safe_with_the_cache():
    await assert_crash_safe(lambda: world(good="COPPER_ORE", units=20),
                            lambda: plan(contract_id="C1", miners=["MINER-1"]), cache=sql_cache)


# --- the contract job ------------------------------------------------------------------------------------------------

def ship_info(symbol: str = "SHIP-1", cargo_capacity: int = 40) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="COMMAND", frame="FRAME_FRIGATE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", cargo_capacity=cargo_capacity)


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
