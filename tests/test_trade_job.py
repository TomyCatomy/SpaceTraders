"""The trade job, the fake market's rules, and the dispatcher trading."""
from datetime import timedelta

import httpx
import pytest
from support.dispatcher import settle
from support.trade import A1, B1, S1, SHIP, SYSTEM, T0, seed, world

from actors.automation import Rule
from actors.dispatcher import Dispatcher, DispatcherPolicy
from actors.fetch import FetchWaypointsState
from actors.jobs import JOBS, Job, JobContext, ShipInfo
from actors.trade import (
    NO_TRADE_COOLDOWN,
    recently_idle,
    trade_job,
)
from harness.crash import make_api, run_actor
from harness.fake_server import FakeServer
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def seed_waypoints(cache: SqlFetchCache, server: FakeServer, at=T0) -> None:
    """Put the system's complete waypoint list into the cache, as a FetchWaypoints at `at` would."""
    waypoints = [Waypoint.model_validate(server._waypoint_json(wp)) for wp in server.waypoints.values()]
    cache.store(FetchWaypointsState(system=SYSTEM, result=waypoints, fetched_at=at, total=len(waypoints),
                                    complete=True))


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
    assert job.burn is True and trade_job(ship_info(), {"burn": False}, context).burn is False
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


async def test_dispatcher_starts_trade_jobs_until_nothing_pays():
    """
    The dispatcher hands its cache to the factory. One round moves the prices (+20 per purchase, -20 per sale), and
    the round's own transactions write the prices they were made at back into the cache (runtime/writeback.py), so
    the factory sees the margin gone and declines the ship at once: no second job flies to B1 to find that out.
    """
    server, store = world(price_step=20, sell_step=20), StateStore.in_memory()
    cache = seed(SqlFetchCache(store.engine), server)
    seed_waypoints(cache, server)
    rule = Rule.starting("trade", params={"min_profit": 1_000})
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
