from datetime import timedelta

import httpx
import pytest

import actors.contract as contract_module
from actors.contract import INFEASIBLE_COOLDOWN, ContractPhase, ContractState, contract_job
from actors.jobs import JOBS, ShipInfo
from actors.navigate import NavigateState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.leases import LeaseConflict
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"
CONTRACT = "/my/contracts/C1"
MARKETS = ["X1-TEST-A1", "X1-TEST-D4", "X1-TEST-S1", "X1-TEST-S2"]
READ_MARKETS = ["GET " + WAYPOINTS, *(f"GET {WAYPOINTS}/{m}/market" for m in MARKETS)]


def travel_calls(dest: str, start_docked: bool = True) -> list[str]:
    """
    What a direct TravelTo trip asks: read ship and waypoints, the destination's market (it sells fuel, so the escape
    reserve is 0), (orbit), navigate, dock.
    """
    return ["GET " + SHIP, "GET " + WAYPOINTS, f"GET {WAYPOINTS}/{dest}/market",
            *(["POST " + SHIP + "/orbit"] if start_docked else []),
            "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]


def world(units: int = 30, accepted: bool = False, contract: bool = True, price_step: int = 0, credits: int = 100_000,
          cargo: dict[str, int] | None = None, status: str = "DOCKED") -> FakeServer:
    """
    A1 (start) -- S1 (30, 0) exports IRON_ORE at 40, 15 per transaction -- D4 (60, 0) wants it (imports it).
    S2 (0, 50) exchanges IRON_ORE cheaper (30), but is a longer trip and its price is not visible from afar.
    Every waypoint sells fuel; the ship's hold takes 40 units.
    """
    server = FakeServer(credits=credits)
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-S1", 30, 0)
    server.add_waypoint("X1-TEST-S2", 0, 50)
    server.add_waypoint("X1-TEST-D4", 60, 0)
    server.add_waypoint("X1-TEST-Z9", 500, 500, sells_fuel=False)  # no market
    server.add_good("X1-TEST-S1", "IRON_ORE", "EXPORT", price=40, volume=15, price_step=price_step)
    server.add_good("X1-TEST-S2", "IRON_ORE", "EXCHANGE", price=30, volume=15, price_step=price_step)
    server.add_good("X1-TEST-D4", "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_good("X1-TEST-S2", "GOLD_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status)
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    if contract:
        server.contract("C1", ("IRON_ORE", "X1-TEST-D4", units), accepted=accepted)
    return server


@pytest.fixture(autouse=True)
def forget_infeasible():
    contract_module._INFEASIBLE.clear()
    yield
    contract_module._INFEASIBLE.clear()


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def order(**kwargs) -> ContractState:
    return ContractState(ship="SHIP-1", **kwargs)


async def run(server: FakeServer, state: ContractState) -> ContractState:
    final, calls = await run_actor(server, StateStore.in_memory(), state)
    assert calls == len(server.calls)
    return final


async def test_buys_at_the_nearest_seller_and_delivers_in_one_round():
    server = world()
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    assert server.calls == [
        "GET " + SHIP, "GET " + CONTRACT, *READ_MARKETS, "POST " + CONTRACT + "/accept",
        *travel_calls("X1-TEST-S1"), f"GET {WAYPOINTS}/X1-TEST-S1/market", "GET /my/agent",
        "POST " + SHIP + "/purchase", "POST " + SHIP + "/purchase",  # 15 + 15: the trade volume limit
        *travel_calls("X1-TEST-D4"), "POST " + CONTRACT + "/deliver", "POST " + CONTRACT + "/fulfill"]
    assert final.sellers == {"IRON_ORE": "X1-TEST-S1"}
    assert (final.bought, final.spent, final.delivered, final.earned) == (30, 30 * 40, 30, 1_000 + 5_000)
    snap = server.snapshot()
    assert snap["credits"] == 100_000 + 1_000 - 30 * 40 + 5_000  # no refuel needed
    assert snap["contracts"] == {"C1": (True, True, [30])}
    assert snap["cargo"] == {"SHIP-1": []}
    assert snap["ships"]["SHIP-1"][:2] == ("DOCKED", "X1-TEST-D4")


async def test_several_rounds_when_the_hold_is_smaller_than_the_order():
    server = world(units=100, price_step=1)
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    purchases = [c for c in server.calls if c.endswith("/purchase")]
    assert len(purchases) == 3 + 3 + 2  # rounds of 40, 40, 20 units, at most 15 per purchase
    assert server.calls.count("POST " + CONTRACT + "/deliver") == 3
    assert final.bought == final.delivered == 100
    assert server.snapshot()["prices"][("X1-TEST-S1", "IRON_ORE")] == 40 + len(purchases)
    assert server.snapshot()["contracts"]["C1"] == (True, True, [100])
    # Each purchase raised the price by one: rounds of 15 + 15 + 10, 15 + 15 + 10, 15 + 5 units.
    assert final.spent == sum(p * n for p, n in zip(range(40, 48), [15, 15, 10, 15, 15, 10, 15, 5]))


async def test_finds_its_contract_when_none_is_given():
    server = world(accepted=True)
    server.contract("OLD", ("IRON_ORE", "X1-TEST-D4", 5), fulfilled=True, accepted=True)
    server.contract("LATE", ("IRON_ORE", "X1-TEST-D4", 5), deadline_to_accept=server.clock.now() - timedelta(1))
    final = await run(server, order())
    assert final.status is Status.DONE, final.last_error
    assert final.contract_id == "C1" and not final.negotiated
    assert "POST " + CONTRACT + "/accept" not in server.calls  # already accepted
    assert server.calls[:2] == ["GET " + SHIP, "GET /my/contracts"]
    assert server.snapshot()["contracts"]["C1"] == (True, True, [30])


async def test_prefers_an_accepted_contract():
    server = world(contract=False)
    server.contract("OFFER", ("IRON_ORE", "X1-TEST-D4", 5))
    server.contract("TAKEN", ("IRON_ORE", "X1-TEST-D4", 5), accepted=True)
    final = await run(server, order())
    assert final.contract_id == "TAKEN" and final.status is Status.DONE


async def test_negotiates_a_contract_when_there_is_none():
    server = world(contract=False, status="IN_ORBIT")
    server.contract("NEW", ("IRON_ORE", "X1-TEST-D4", 10), offer=True)
    final = await run(server, order())
    assert final.status is Status.DONE, final.last_error
    assert final.contract_id == "NEW" and final.negotiated
    assert server.calls[:4] == ["GET " + SHIP, "GET /my/contracts", "POST " + SHIP + "/dock",
                                "POST " + SHIP + "/negotiate/contract"]
    assert server.snapshot()["contracts"] == {"NEW": (True, True, [10])}


async def test_good_not_sold_in_the_system_fails_before_accepting():
    server = world(contract=False)
    server.contract("C1", ("GOLD_ORE", "X1-TEST-D4", 10))  # S2 only imports it
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.FAILED and final.failed_permanently and final.failures == 1
    assert "ContractError" in final.last_error and "GOLD_ORE is not sold in X1-TEST" in final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT, *READ_MARKETS]
    assert server.snapshot()["contracts"]["C1"] == (False, False, [0])


async def test_too_few_credits_fails_before_buying():
    server = world(credits=100)  # +1000 on accepting; 30 units at 40 cost 1200
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.FAILED and final.failed_permanently
    assert "not enough credits" in final.last_error
    assert server.calls[-1] == "GET /my/agent"
    assert not any(c.endswith("/purchase") for c in server.calls)


async def test_price_above_the_limit_fails_before_buying():
    server = world()
    final = await run(server, order(contract_id="C1", max_unit_price=39))
    assert final.status is Status.FAILED and "above the limit 39" in final.last_error
    assert server.calls[-1] == f"GET {WAYPOINTS}/X1-TEST-S1/market"


async def test_uses_the_cargo_already_on_board():
    server = world(accepted=True, cargo={"IRON_ORE": 12, "FOOD": 8})
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    assert final.bought == 18 and final.delivered == 30
    assert server.snapshot()["cargo"] == {"SHIP-1": [("FOOD", 8)]}  # other cargo is left alone


async def test_delivers_without_reading_markets_when_the_goods_are_on_board():
    server = world(accepted=True, cargo={"IRON_ORE": 30})
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT, *travel_calls("X1-TEST-D4"),
                            "POST " + CONTRACT + "/deliver", "POST " + CONTRACT + "/fulfill"]


async def test_hold_full_of_other_goods_fails():
    server = world(accepted=True, cargo={"FOOD": 40})
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.FAILED and "hold is full" in final.last_error


async def test_fulfilled_contract_is_done_after_reading_it():
    server = world(accepted=True)
    server.contracts["C1"].fulfilled = True
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.DONE
    assert server.calls == ["GET " + SHIP, "GET " + CONTRACT]


async def test_other_contract_types_are_refused():
    server = world(contract=False)
    server.contract("C1", ("IRON_ORE", "X1-TEST-D4", 10), type="TRANSPORT")
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.FAILED and "only PROCUREMENT" in final.last_error


async def test_cheapest_visible_price_wins_over_distance():
    server = world()
    server.add_ship("PROBE-1", "X1-TEST-S1", fuel=0, fuel_capacity=0)  # our ships make both prices visible
    server.add_ship("PROBE-2", "X1-TEST-S2", fuel=0, fuel_capacity=0)
    final = await run(server, order(contract_id="C1"))
    assert final.status is Status.DONE, final.last_error
    assert final.sellers == {"IRON_ORE": "X1-TEST-S2"} and final.spent == 30 * 30


# --- crash safety --------------------------------------------------------------------------------------------------


async def test_resume_after_a_lost_purchase_response_does_not_buy_again():
    server, store = world(units=20), StateStore.in_memory()
    # The purchase was applied (15 units on board, credits spent) but the process died before saving it.
    reference = await run(world(units=20), order(contract_id="C1"))
    state = order(contract_id="C1", phase=ContractPhase.BUY)
    for field in ("system", "coords", "marketplaces", "sells", "sellers", "deliveries", "cargo_capacity"):
        setattr(state, field, getattr(reference, field))
    state.markets_read, state.accepted, state.market_cursor = True, True, len(MARKETS)
    state.deliveries[0].unitsFulfilled = 0
    state.location, state.nav_status, state.price, state.trade_volume, state.credits = (
        "X1-TEST-S1", "DOCKED", 40, 15, 101_000)
    server.contracts["C1"].accepted = True
    server.ships["SHIP-1"].location = "X1-TEST-S1"
    server.ships["SHIP-1"].cargo = {"IRON_ORE": 15}
    store.save(state)
    final, _ = await run_actor(server, store, actor_id=state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert server.calls[:4] == ["GET " + SHIP, "GET " + CONTRACT, f"GET {WAYPOINTS}/X1-TEST-S1/market",
                                "GET /my/agent"]
    assert final.bought == 5  # only the missing 5, not another 15


@pytest.mark.parametrize("units,price_step", [(30, 0), (60, 1)])
async def test_contract_is_crash_safe(units, price_step):
    report = await assert_crash_safe(lambda: world(units=units, price_step=price_step),
                                     lambda: order(contract_id="C1"))
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_negotiated_contract_is_crash_safe():
    def make_world() -> FakeServer:
        server = world(contract=False, status="IN_ORBIT", cargo={"IRON_ORE": 5}, price_step=2)
        server.contract("NEW", ("IRON_ORE", "X1-TEST-D4", 50), offer=True)
        return server
    await assert_crash_safe(make_world, order)


# --- leases and the fake server ------------------------------------------------------------------------------------


async def test_contract_holds_its_ship_and_its_contract():
    server, store = world(), StateStore.in_memory()
    server.add_ship("SHIP-2", "X1-TEST-A1")
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        work = order(contract_id="C1")
        supervisor.add(work)
        with pytest.raises(LeaseConflict):
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-TEST-D4"))
        with pytest.raises(LeaseConflict):
            supervisor.add(ContractState(ship="SHIP-2", contract_id="C1"))
        assert (await supervisor.wait(work.actor_id)).status is Status.DONE


async def test_fake_market_trading_rules():
    server = world()
    game = make_api(server.transport())
    market = await game.systems.get_market("X1-TEST", "X1-TEST-S1")
    assert market.tradeGoods is None and [i.symbol for i in market.exports] == ["IRON_ORE"]  # no ship there
    market = await game.systems.get_market("X1-TEST", "X1-TEST-A1")
    assert [g.symbol for g in market.tradeGoods] == ["FUEL"]  # SHIP-1 is there
    server.ships["SHIP-1"].location = "X1-TEST-D4"
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.fleet.purchase("SHIP-1", "IRON_ORE", 1)
    assert refused.value.response.json()["error"]["code"] == 4601  # D4 only imports it
    server.ships["SHIP-1"].location = "X1-TEST-S1"
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.fleet.purchase("SHIP-1", "IRON_ORE", 16)
    assert refused.value.response.json()["error"]["code"] == 4604  # above the trade volume
    bought = await game.fleet.purchase("SHIP-1", "IRON_ORE", 15)
    assert bought.transaction.totalPrice == 600 and bought.agent.credits == 100_000 - 600
    assert (await game.fleet.get_cargo("SHIP-1")).units == 15
    await game.contracts.accept("C1")
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.contracts.deliver("C1", "SHIP-1", "IRON_ORE", 15)
    assert refused.value.response.json()["error"]["code"] == 4510  # not at the destination


# --- with the cache ------------------------------------------------------------------------------------------------


async def test_cache_shares_static_reads_with_travel_and_the_next_contract():
    server, store = world(units=10), StateStore.in_memory()
    _, uncached_calls = await run_actor(world(units=10), StateStore.in_memory(), order(contract_id="C1"))
    first, first_calls = await run_actor(server, store, order(contract_id="C1"), cache=sql_cache)
    assert first.status is Status.DONE, first.last_error
    # the two trips read neither the waypoints nor their destination's market (escape reserve) again
    assert first_calls == uncached_calls - 4
    assert server.calls.count("GET " + WAYPOINTS) == 1  # both trips took the contract's waypoint read from the cache
    server.calls.clear()
    server.contract("C2", ("IRON_ORE", "X1-TEST-D4", 10))
    second, second_calls = await run_actor(server, store, order(contract_id="C2"), cache=sql_cache)
    assert second.status is Status.DONE, second.last_error
    assert not any(c.startswith("GET " + WAYPOINTS) and "S1/market" not in c for c in server.calls)
    assert second_calls == first_calls - len(READ_MARKETS)  # no discovery either
    assert server.calls.count(f"GET {WAYPOINTS}/X1-TEST-S1/market") == 1  # the price at the seller is read fresh


async def scout(server: FakeServer, store: StateStore, *markets: str) -> None:
    """A probe visits `markets` and reads them through the cache, which keeps their prices."""
    from actors.fetch import FetchMarketState
    probe = server.add_ship("PROBE-1", markets[0], fuel=0, fuel_capacity=0)
    for market in markets:
        probe.location = market
        final, _ = await run_actor(server, store, FetchMarketState(system="X1-TEST", waypoint=market), cache=sql_cache)
        assert final.result.tradeGoods
    del server.ships["PROBE-1"]


async def test_recent_cached_prices_pick_the_cheapest_seller():
    server, store = world(), StateStore.in_memory()
    await scout(server, store, "X1-TEST-S1", "X1-TEST-S2")
    final, _ = await run_actor(server, store, order(contract_id="C1"), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.prices_seen == {"X1-TEST-S1": {"IRON_ORE": 40}, "X1-TEST-S2": {"IRON_ORE": 30}}
    assert final.sellers == {"IRON_ORE": "X1-TEST-S2"} and final.spent == 30 * 30


async def test_old_cached_prices_are_ignored():
    server, store = world(), StateStore.in_memory()
    await scout(server, store, "X1-TEST-S2")
    server.clock.advance(2 * 3600)  # older than PRICE_MAX_AGE
    final, _ = await run_actor(server, store, order(contract_id="C1"), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.prices_seen == {} and final.sellers == {"IRON_ORE": "X1-TEST-S1"}  # the distance rule


@pytest.mark.parametrize("units,price_step", [(30, 0), (60, 1)])
async def test_contract_is_crash_safe_with_the_cache(units, price_step):
    report = await assert_crash_safe(lambda: world(units=units, price_step=price_step),
                                     lambda: order(contract_id="C1"), cache=sql_cache)
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_negotiated_contract_is_crash_safe_with_the_cache():
    def make_world() -> FakeServer:
        server = world(contract=False, status="IN_ORBIT", cargo={"IRON_ORE": 5}, price_step=2)
        server.contract("NEW", ("IRON_ORE", "X1-TEST-D4", 50), offer=True)
        return server
    await assert_crash_safe(make_world, order, cache=sql_cache)


# --- the contract job ------------------------------------------------------------------------------------------------


def ship_info(symbol: str = "SHIP-1", cargo_capacity: int = 40) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="COMMAND", frame="FRAME_FRIGATE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", cargo_capacity=cargo_capacity)


def test_contract_job_is_registered_and_needs_a_hold():
    assert JOBS.get("contract").factory is contract_job
    assert contract_job(ship_info(cargo_capacity=0), {}) is None
    job = contract_job(ship_info(), {"contract_id": "C1", "max_unit_price": 60, "negotiate": False})
    assert (job.ship, job.contract_id, job.max_unit_price, job.negotiate) == ("SHIP-1", "C1", 60, False)
    assert "ship:SHIP-1" in job.tree_claims()


async def test_contract_job_declines_for_a_while_after_an_infeasible_contract():
    server = world(contract=False)
    server.contract("C1", ("GOLD_ORE", "X1-TEST-D4", 10))  # not sold in the system
    final = await run(server, contract_job(ship_info(), {}))
    assert final.status is Status.FAILED and "GOLD_ORE is not sold" in final.last_error
    assert contract_job(ship_info(), {}) is None  # any ship: the agent's one contract is the problem
    assert contract_job(ship_info("SHIP-2"), {"contract_id": "C1"}) is None
    assert contract_job(ship_info(), {"contract_id": "OTHER"}) is not None
    server.clock.advance(INFEASIBLE_COOLDOWN.total_seconds())
    assert contract_job(ship_info(), {}) is not None


async def test_no_contract_and_no_negotiating_fails_and_declines():
    server = world(contract=False)
    final = await run(server, order(negotiate=False))
    assert final.status is Status.FAILED and "negotiating is off" in final.last_error
    assert contract_job(ship_info(), {"negotiate": False}) is None
