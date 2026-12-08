"""PlanContract: picking the contract and a source per good."""
from datetime import timedelta

from support.contract_plan import ASTEROID, plan, run, ship_info, sql_cache, world

from actors.contract_plan import contract_job
from harness.crash import run_actor
from runtime.state import Status
from runtime.store import StateStore

SHIP = "/my/ships/SHIP-1"


WAYPOINTS = "/systems/X1-TEST/waypoints"


CONTRACT = "/my/contracts/C1"


MARKETS = ["X1-TEST-A1", "X1-TEST-D4", "X1-TEST-S1", "X1-TEST-S2"]


READ_MARKETS = ["GET " + WAYPOINTS, *(f"GET {WAYPOINTS}/{m}/market" for m in MARKETS)]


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
