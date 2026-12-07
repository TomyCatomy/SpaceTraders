from datetime import timedelta

import httpx
import pytest
from test_dispatcher import settle

import actors.trade.state as trade_state
from actors.dispatcher import Dispatcher, DispatcherPolicy, JobRule
from actors.fetch import FetchMarketState, FetchWaypointsState
from actors.jobs import JOBS, Job, JobContext, ShipInfo
from actors.trade import (
    DEFAULT_FUEL_PRICE,
    NO_TRADE_COOLDOWN,
    Quote,
    TradeState,
    market_quotes,
    plan_trades,
    recently_idle,
    trade_job,
    trade_units,
)
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SYSTEM = "X1-TEST"
A1, B1, S1, S2 = "X1-TEST-A1", "X1-TEST-B1", "X1-TEST-S1", "X1-TEST-S2"
SHIP = "/my/ships/SHIP-1"
WAYPOINTS = "/systems/X1-TEST/waypoints"
T0 = FakeClock().now()


def world(price_step: int = 0, sell_step: int = 0, credits: int = 100_000, cargo: dict[str, int] | None = None,
          ) -> FakeServer:
    """
    A1 (0, 0) start -- B1 (20, 0) exports COPPER at 50, 10 per transaction -- S1 (40, 0) imports it, pays 120.
    S2 (0, 30) pays 100 for it. Every waypoint is a market selling fuel at 72; the ship's hold takes 40 units.
    """
    server = FakeServer(credits=credits)
    for symbol, x, y in [(A1, 0, 0), (B1, 20, 0), (S1, 40, 0), (S2, 0, 30)]:
        server.add_waypoint(symbol, x, y)
    server.add_good(B1, "COPPER", "EXPORT", price=50, volume=10, price_step=price_step)
    server.add_good(S1, "COPPER", "IMPORT", price=130, volume=10, sell=120, sell_step=sell_step)
    server.add_good(S2, "COPPER", "IMPORT", price=110, volume=10, sell=100)
    server.add_ship("SHIP-1", A1)
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    return server


def markets_as_seen(server: FakeServer) -> list[Market]:
    """Every market of `server` read as if a probe were there (prices included); `server` is left unchanged."""
    out = []
    for symbol in server.waypoints:
        probe = server.add_ship("PROBE-X", symbol, fuel=0, fuel_capacity=0)
        out.append(Market.model_validate(server._market({}, symbol).json()["data"]))
        del server.ships[probe.symbol]
    return out


def seed(cache: SqlFetchCache, server: FakeServer, at=T0) -> SqlFetchCache:
    """Put every market's prices into the cache, as a scout reading them at `at` would (once per database)."""
    if cache.reader.markets(SYSTEM):
        return cache
    for market in markets_as_seen(server):
        cache.store(FetchMarketState(system=SYSTEM, waypoint=market.symbol, result=market, fetched_at=at))
    return cache


def seed_waypoints(cache: SqlFetchCache, server: FakeServer, at=T0) -> None:
    """Put the system's complete waypoint list into the cache, as a FetchWaypoints at `at` would."""
    waypoints = [Waypoint.model_validate(server._waypoint_json(wp)) for wp in server.waypoints.values()]
    cache.store(FetchWaypointsState(system=SYSTEM, result=waypoints, fetched_at=at, total=len(waypoints),
                                    complete=True))


def seeded_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), world())


def seeded_quotes(server: FakeServer, at=T0) -> dict[str, dict[str, Quote]]:
    return {m.symbol: {q.good: q for q in market_quotes(m, at)} for m in markets_as_seen(server)}


@pytest.fixture(autouse=True)
def forget_idle():
    trade_state._IDLE.clear()
    yield
    trade_state._IDLE.clear()


# --- the planner ---------------------------------------------------------------------------------------------------

COORDS = {A1: (0, 0), B1: (20, 0), S1: (40, 0), S2: (0, 30)}


def quote(market: str, good: str = "COPPER", listing: str = "EXPORT", buy: int = 50, sell: int = 45,
          volume: int = 10, at=T0) -> Quote:
    return Quote(market=market, good=good, listing=listing, purchase_price=buy, sell_price=sell, trade_volume=volume,
                 at=at)


QUOTES = [quote(B1), quote(S1, listing="IMPORT", buy=130, sell=120), quote(S2, listing="IMPORT", buy=110, sell=100),
          quote(A1, good="FUEL", listing="EXCHANGE", buy=72, sell=64, volume=180)]


def plans(quotes=QUOTES, **kwargs):
    args = dict(free_cargo=40, credits=100_000, speed=30, fuel_capacity=400)
    return plan_trades(quotes, COORDS, A1, **(args | kwargs))


def test_trade_units_model_price_drift_and_limits():
    # 5% per transaction of 10 units: buy 50, 53, 55; sell 120, 114, 108; three transactions at most.
    assert trade_units(50, 10, 120, 10, cap=40, budget=10_000) == (30, 500 + 530 + 550, 1200 + 1140 + 1080)
    assert trade_units(50, 10, 120, 10, cap=40, budget=10_000, max_batches=5) == (40, 2_160, 4_440)
    assert trade_units(50, 10, 120, 10, cap=12, budget=10_000) == (12, 500 + 2 * 53, 1200 + 2 * 114)
    assert trade_units(50, 10, 120, 10, cap=40, budget=700) == (13, 500 + 3 * 53, 1200 + 3 * 114)  # credits
    assert trade_units(50, 10, 120, 5, cap=40, budget=10_000) == (15, 500 + 5 * 53, 600 + 570 + 540)  # sell volume
    assert trade_units(100, 10, 104, 10, cap=40, budget=10_000) == (10, 1_000, 1_040)  # drift ends the margin
    assert trade_units(50, 10, 120, 10, cap=40, budget=10_000, price_step=0) == (30, 1_500, 3_600)


def test_plan_ranks_by_profit_per_hour_and_counts_fuel():
    best, other = plans()
    assert (best.good, best.buy_market, best.sell_market, best.units) == ("COPPER", B1, S1, 30)
    assert (best.cost, best.revenue) == (1_580, 3_420)
    assert best.fuel == 20 + 20 and best.fuel_cost == 29  # 40 tank units at 72 per 100
    assert best.profit == 3_420 - 1_580 - 29
    assert best.seconds == 32 + 32 + 60 and best.profit_per_hour == pytest.approx(best.profit * 3600 / 124)
    assert (other.sell_market, other.fuel) == (S2, 20 + 36)
    assert plans(quotes=QUOTES[:3])[0].fuel_cost == 40 * DEFAULT_FUEL_PRICE // 100  # no FUEL price known


def test_plan_prefers_the_faster_route_per_hour():
    far = quote(S1, listing="IMPORT", buy=130, sell=125)  # pays a little more, but S1 is now far away
    coords = COORDS | {S1: (400, 0)}
    best = plan_trades([quote(B1), far, QUOTES[2]], coords, A1, free_cargo=40, credits=None, speed=30,
                       fuel_capacity=400)[0]
    assert best.sell_market == S2


def test_plan_respects_credits_and_the_reserve():
    assert plans(credits=10_029 + 700, credit_reserve=10_000)[0].units == 13  # 700 left after fuel buys 13 units
    assert plans(credits=10_000, credit_reserve=10_000) == []
    assert plans(credits=None)[0].units == 30


def test_plan_respects_hold_trade_volume_and_min_profit():
    assert plans(free_cargo=5)[0].units == 5
    assert plans(free_cargo=0) == []
    assert plans(max_batches=1)[0].units == 10
    best = plans()[0]
    assert [p.sell_market for p in plans(min_profit=best.profit)] == [S1]
    assert plans(min_profit=best.profit + 1) == []


def test_plan_ignores_stale_prices_and_never_buys_imports():
    stale = [quote(B1, at=T0 - timedelta(hours=2)), *QUOTES[1:]]
    assert plans(quotes=stale, since=T0 - timedelta(hours=1)) == []
    assert plans(quotes=stale, since=None) != []
    only_imports = [quote(S1, listing="IMPORT", buy=10, sell=120), quote(S2, listing="IMPORT", buy=110, sell=100)]
    assert [(p.buy_market, p.sell_market) for p in plans(quotes=only_imports)] == []


# --- execution -----------------------------------------------------------------------------------------------------

def order(**kwargs) -> TradeState:
    return TradeState(ship="SHIP-1", **kwargs)


def travel_calls(read_waypoints: bool = False) -> list[str]:
    return ["GET " + SHIP, *(["GET " + WAYPOINTS] if read_waypoints else []), "POST " + SHIP + "/orbit",
            "POST " + SHIP + "/navigate", "POST " + SHIP + "/dock"]


async def test_trades_one_round_from_cached_prices():
    server, store = world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, calls = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert server.calls == [
        "GET " + SHIP, "GET " + WAYPOINTS, "GET /my/agent", *travel_calls(), f"GET {WAYPOINTS}/{B1}/market",
        "GET /my/agent", *["POST " + SHIP + "/purchase"] * 3, *travel_calls(), f"GET {WAYPOINTS}/{S1}/market",
        *["POST " + SHIP + "/sell"] * 3]
    assert (final.plan, final.rounds_done, final.reason) == (None, 1, None)
    assert (final.bought, final.spent, final.sold, final.earned) == (30, 1_500, 30, 3_600)
    assert final.profit == 2_100
    snap = server.snapshot()
    assert snap["credits"] == 100_000 + 2_100  # no refuel needed
    assert snap["cargo"] == {"SHIP-1": []}
    assert snap["ships"]["SHIP-1"][:2] == ("DOCKED", S1)


async def test_trades_without_a_cache_from_given_prices():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), order(quotes=seeded_quotes(server)))
    assert final.status is Status.DONE, final.last_error
    assert final.profit == 2_100 and server.snapshot()["cargo"] == {"SHIP-1": []}


async def test_no_known_prices_means_no_trade():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), order())
    assert final.status is Status.DONE and final.rounds_done == 0
    assert "no trade route" in final.reason
    assert server.calls == ["GET " + SHIP, "GET " + WAYPOINTS, "GET /my/agent"]
    assert recently_idle("SHIP-1") == final.reason


async def test_stale_cached_prices_are_ignored():
    server, store = world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server, at=T0 - timedelta(hours=2))
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.rounds_done == 0 and "no trade route" in final.reason
    final, _ = await run_actor(server, store, order(price_max_age=timedelta(hours=3)),
                               cache=lambda st: SqlFetchCache(st.engine))
    assert final.rounds_done == 1


async def test_vanished_margin_is_rechecked_before_buying():
    server, store = world(), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    server.waypoints[B1].goods["COPPER"].price = 115  # since the scout was there
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE and final.rounds_done == 0
    assert not any(c.endswith("/purchase") for c in server.calls)
    assert "no trade route" in final.reason  # replanned with the fresh price: nothing left
    assert final.replans == 1 and final.location == B1
    assert server.snapshot()["credits"] == 100_000


async def test_vanished_margin_switches_to_another_route():
    server, store = world(), StateStore.in_memory()
    server.add_good(S2, "IRON", "EXPORT", price=10, volume=20)
    server.add_good(B1, "IRON", "IMPORT", price=60, volume=20, sell=50)
    seed(SqlFetchCache(store.engine), server)
    server.waypoints[B1].goods["COPPER"].price = 115
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE and final.rounds_done == 1, final.reason
    assert (final.bought, final.sold) == (40, 40) and final.profit == 40 * (50 - 10)
    assert server.snapshot()["ships"]["SHIP-1"][1] == B1  # IRON bought at S2 and sold at B1


async def test_keeps_the_credit_reserve():
    server, store = world(credits=10_000), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(credit_reserve=9_400, min_profit=100),
                               cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE and final.rounds_done == 1, final.reason
    assert final.spent <= 600 and server.snapshot()["credits"] >= 9_400


async def test_rounds_until_no_route_pays():
    server, store = world(price_step=3, sell_step=3), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(rounds=None, min_profit=1_000),
                               cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert final.rounds_done >= 2 and "no trade route" in final.reason
    assert final.bought == final.sold and server.snapshot()["cargo"] == {"SHIP-1": []}
    assert recently_idle("SHIP-1") is None  # it did trade


async def test_uses_the_cargo_already_on_board():
    server, store = world(cargo={"COPPER": 12, "FOOD": 8}), StateStore.in_memory()
    seed(SqlFetchCache(store.engine), server)
    final, _ = await run_actor(server, store, order(), cache=lambda st: SqlFetchCache(st.engine))
    assert final.status is Status.DONE, final.last_error
    assert (final.bought, final.sold) == (20, 32)  # 20 free; 12 were aboard
    assert server.snapshot()["cargo"] == {"SHIP-1": [("FOOD", 8)]}


# --- crash safety --------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("rounds", [1, 2])
async def test_trade_is_crash_safe_with_the_cache(rounds):
    report = await assert_crash_safe(lambda: world(price_step=1, sell_step=1), lambda: order(rounds=rounds),
                                     cache=seeded_cache)
    assert report.scenarios == 2 * report.reference_calls > 20


async def test_trade_is_crash_safe_without_a_cache():
    report = await assert_crash_safe(lambda: world(price_step=1, sell_step=1),
                                     lambda: order(quotes=seeded_quotes(world())))
    assert report.scenarios == 2 * report.reference_calls > 20


# --- the trade job -------------------------------------------------------------------------------------------------

def ship_info(cargo_capacity: int = 40, cargo_units: int = 0) -> ShipInfo:
    return ShipInfo(symbol="SHIP-1", role="HAULER", frame="FRAME_LIGHT_FREIGHTER", system=SYSTEM, waypoint=A1,
                    nav_status="DOCKED", fuel=400, fuel_capacity=400, cargo_units=cargo_units,
                    cargo_capacity=cargo_capacity)


def test_trade_job_is_registered_with_a_context():
    job = JOBS.get("trade")
    assert job.factory is trade_job and job.wants_context
    assert job.build(ship_info(), {}) is None  # no cache in an empty context


def test_job_registry_still_calls_two_argument_factories():
    seen = []
    job = Job("plain", lambda ship, params: seen.append((ship.symbol, params)), "")
    job.build(ship_info(), {"x": 1}, JobContext(now=T0))
    assert seen == [("SHIP-1", {"x": 1})]


def test_trade_job_declines_without_a_profitable_cached_route():
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    context = JobContext(now=T0, cache=cache)
    assert trade_job(ship_info(), {}, context) is None  # nothing cached
    seed(cache, world())
    assert trade_job(ship_info(), {}, context) is None  # prices, but no coordinates to plan the trips with
    seed_waypoints(cache, world())
    job = trade_job(ship_info(), {"min_profit": 700, "credit_reserve": 5, "price_max_age": 600, "rounds": None},
                    context)
    assert (job.ship, job.min_profit, job.credit_reserve, job.rounds) == ("SHIP-1", 700, 5, None)
    assert job.price_max_age == timedelta(minutes=10) and "ship:SHIP-1" in job.tree_claims()
    assert trade_job(ship_info(cargo_capacity=0), {}, context) is None
    assert trade_job(ship_info(cargo_units=40), {}, context) is None  # hold full
    assert trade_job(ship_info(), {"min_profit": 100_000}, context) is None
    assert trade_job(ship_info(), {}, JobContext(now=T0 + timedelta(hours=2), cache=cache)) is None  # stale
    assert trade_job(ship_info(), {}, JobContext(now=T0)) is None  # no cache


async def test_trade_job_declines_for_a_while_after_a_run_without_trade():
    server, store = world(), StateStore.in_memory()
    cache = seed(SqlFetchCache(store.engine), server)
    seed_waypoints(cache, server)
    server.waypoints[B1].goods["COPPER"].price = 115
    context = JobContext(now=T0, cache=cache)
    job = trade_job(ship_info(), {}, context)
    final, _ = await run_actor(server, store, job, cache=lambda st: SqlFetchCache(st.engine))
    assert final.rounds_done == 0
    # The fresh read at B1 is in the cache now, so the cache agrees; and the ship is remembered as idle anyway.
    assert recently_idle("SHIP-1") is not None
    assert trade_job(ship_info(), {}, JobContext(now=server.clock.now(), cache=cache)) is None
    server.clock.advance(NO_TRADE_COOLDOWN.total_seconds())
    assert recently_idle("SHIP-1") is None


# --- the fake server -----------------------------------------------------------------------------------------------

async def test_fake_market_selling_rules():
    server = world(sell_step=2, cargo={"COPPER": 25, "GOLD": 1})
    game = make_api(server.transport())
    server.ships["SHIP-1"].location = S1
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.fleet.sell("SHIP-1", "GOLD", 1)
    assert refused.value.response.json()["error"]["code"] == 4602  # not traded here
    with pytest.raises(httpx.HTTPStatusError) as refused:
        await game.fleet.sell("SHIP-1", "COPPER", 11)
    assert refused.value.response.json()["error"]["code"] == 4604  # above the trade volume
    sold = await game.fleet.sell("SHIP-1", "COPPER", 10)
    assert (sold.transaction.totalPrice, sold.transaction.type, sold.agent.credits) == (1_200, "SELL", 101_200)
    assert sold.cargo.units == 16 and server.snapshot()["sell_prices"][(S1, "COPPER")] == 118


# --- with the dispatcher -------------------------------------------------------------------------------------------

async def test_dispatcher_starts_trade_jobs_until_nothing_pays():
    """
    The dispatcher hands its cache to the factory. One round moves the prices (+20 per purchase, -20 per sale), and
    the round's own transactions write the prices they were made at back into the cache (runtime/writeback.py), so
    the factory sees the margin gone and declines the ship at once: no second job flies to B1 to find that out.
    """
    server, store = world(price_step=20, sell_step=20), StateStore.in_memory()
    cache = seed(SqlFetchCache(store.engine), server)
    seed_waypoints(cache, server)
    rule = JobRule(job="trade", params={"min_profit": 1_000})
    async with Supervisor(StepContext(make_api(server.transport()), server.clock, cache=cache), store) as supervisor:
        dispatcher = Dispatcher(supervisor, DispatcherPolicy(rules=[rule], rescan_seconds=None))
        await dispatcher.start()
        await settle(supervisor, dispatcher)
        trades = [s for s in store.load() if s.kind == "trade"]
        assert [(t.status, t.rounds_done) for t in trades] == [(Status.DONE, 1)]
        bought, sold = (cache.reader.prices("COPPER", since=server.clock.now() - timedelta(hours=1)))[:2]
        assert (bought.market, bought.purchase_price) == (B1, 90)  # the last of 50, 70, 90
        assert (sold.market, sold.sell_price) == (S1, 80)  # the last of 120, 100, 80
    assert server.snapshot()["cargo"] == {"SHIP-1": []}
    assert server.calls.count("POST " + SHIP + "/purchase") == 3
    assert server.calls.count("POST " + SHIP + "/navigate") == 2  # B1 and S1, no second trip
