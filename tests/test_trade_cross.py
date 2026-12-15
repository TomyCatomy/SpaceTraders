"""Cross-system trade: jump links from the cache, the planner pricing jumps, TradeRoute jumping, the job, HQ."""
from support.jump import A1, B1, G1, G2, HOME, M1, M2, T0, gate_cache, seed_gates, two_systems

from actors.jobs import JobContext, ShipInfo
from actors.jump import JumpLink, cached_links, gate_view
from actors.routing import travel_seconds
from actors.trade import Quote, TradeState, plan_trades, trade_job
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

COORDS = {A1: (0, 0), B1: (20, 0), G1: (100, 0), G2: (0, 0), M1: (30, 0), M2: (60, 0)}
LINKS = [JumpLink(origin=G1, dest=G2, antimatter=5_000, cooldown=600),
         JumpLink(origin=G2, dest=G1, antimatter=5_000, cooldown=600)]
COPPER = [Quote(market=B1, good="COPPER", listing="EXPORT", purchase_price=50, sell_price=45, trade_volume=10, at=T0),
          Quote(market=M1, good="COPPER", listing="IMPORT", purchase_price=510, sell_price=500, trade_volume=10, at=T0)]


def plans(links=LINKS, quotes=COPPER, **kwargs):
    args = dict(free_cargo=40, credits=None, speed=30, fuel_capacity=400, fuel_price=100, price_step=0) | kwargs
    return plan_trades(quotes, COORDS, A1, jumps=links, **args)


def test_a_route_across_the_gate_pays_the_antimatter_and_the_cooldown():
    [plan] = plans()
    assert (plan.buy_market, plan.sell_market, plan.jump_costs, plan.units) == (B1, M1, (0, 5_000), 30)
    flights = sum(travel_seconds(d, 30) for d in (20, 80, 30))  # A1 -> B1, B1 -> G1, G2 -> M1
    assert 0 < plan.seconds - flights - 600 < 60  # the cooldown is counted as time, plus the round's overhead
    assert plan.profit == 30 * 450 - plan.fuel_cost - 5_000 and plan.leg_fuel[1] == 110


def test_no_link_or_a_jump_that_costs_more_than_the_margin_is_no_route():
    assert plans(links=[]) == [] and plans(links=LINKS[1:]) == []  # only the way back
    assert plans(links=[link.model_copy(update={"antimatter": 20_000}) for link in LINKS]) == []


def test_without_jumps_one_system_is_planned_as_before():
    home = [q for q in COPPER if q.market.startswith(HOME)]
    assert plan_trades(home, COORDS, A1, free_cargo=40, credits=None, speed=30, fuel_capacity=400) == []


def test_cached_links_need_both_gates_built():
    cache = gate_cache(StateStore.in_memory())
    view = gate_view(cache.reader, HOME)
    assert (view.gate, view.under_construction) == (G1, False)
    assert [(c.gate, c.under_construction, c.jump_price, c.price_known) for c in view.connections] == [
        (G2, False, 5_000, True), ("X1-FAR-G3", True, 5_000, True)]  # the price at our gate is known
    assert [(link.origin, link.dest) for link in cached_links(cache.reader, HOME)] == [(G1, G2), (G2, G1)]


def ship_info() -> ShipInfo:
    return ShipInfo(symbol="SHIP-1", role="HAULER", frame="FRAME_LIGHT_FREIGHTER", system=HOME, waypoint=A1,
                    nav_status="DOCKED", fuel=400, fuel_capacity=400, cargo_capacity=40)


def test_the_trade_job_plans_across_the_gate_only_when_asked():
    context = JobContext(now=T0, cache=gate_cache(StateStore.in_memory()))
    assert trade_job(ship_info(), {}, context) is None  # nothing pays at home
    state = trade_job(ship_info(), {"cross_system": True, "rounds": 2}, context)
    assert state is not None and state.cross_system and state.rounds == 2


def cross_order(rounds: int = 1) -> TradeState:
    return TradeState(ship="SHIP-1", cross_system=True, rounds=rounds, burn=False)


async def test_trade_route_buys_jumps_and_sells_and_comes_back():
    server, store = two_systems(), StateStore.in_memory()
    final, _ = await run_actor(server, store, cross_order(rounds=2), cache=gate_cache)
    assert final.status is Status.DONE, final.last_error
    assert [(r.good, r.buy_market, r.sell_market) for r in final.history] == [("COPPER", B1, M1), ("IRON", M2, A1)]
    assert server.jumps == [("SHIP-1", G1, G2), ("SHIP-1", G2, G1)] and server.ships["SHIP-1"].location == A1
    assert final.profit > 10_000 and server.credits > 100_000 + final.profit - 2 * 5_000 - 1_000
    jumps = [e for e in SqlFetchCache(store.engine).reader.ledger() if e.kind == "JUMP"]
    assert [(e.amount, e.actor_kind) for e in jumps] == [(-5_000, "trade"), (-5_000, "trade")]


async def test_without_cross_system_the_same_cache_has_no_route():
    final, calls = await run_actor(two_systems(), StateStore.in_memory(), TradeState(ship="SHIP-1"), cache=gate_cache)
    assert final.status is Status.DONE and final.rounds_done == 0 and "no trade route" in final.reason


async def test_cross_system_trade_is_crash_safe():
    await assert_crash_safe(two_systems, cross_order, cache=gate_cache)


def test_seeding_twice_keeps_one_copy():
    cache = gate_cache(StateStore.in_memory())
    assert seed_gates(cache, two_systems()) is cache and len(cache.reader.markets(HOME)) == 3
