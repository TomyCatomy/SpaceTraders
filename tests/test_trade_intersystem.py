"""Trade between systems: bought only where the ship is, preferred only when it pays more per hour, several jumps,
a destination price that moved, and switching it on while a pool runs."""
from support.hq import running_hq, start_operation
from support.jump import A1, B1, G1, G2, HOME, M1, NB, T0, gate_cache, markets_as_seen, seed_gates, two_systems

from actors.fetch import FetchJumpGateState, FetchMarketState, FetchWaypointsState
from actors.jobs import JobContext, ShipInfo
from actors.trade import TradeState, cached_quotes, trade_job, trade_reach
from actors.trade.actor import _known_routes
from actors.trade.systems import expected_sale, remaining_via, sell_only
from harness.crash import assert_crash_safe, run_actor
from models.systems.jump_gate import JumpGate
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

FAR, G3, N1 = "X1-DEEP", "X1-DEEP-G3", "X1-DEEP-N1"  # one jump beyond X1-NB


def three_systems():
    """two_systems, plus X1-DEEP behind X1-NB's gate, where N1 pays 900 for B1's COPPER."""
    server = two_systems()
    server.add_waypoint(N1, 10, 0)
    server.add_gate(G3, 0, 0, [G2])
    server.waypoints[G2].connections.append(G3)
    server.add_good(G2, "ANTIMATTER", "EXCHANGE", price=5_000, volume=1)
    server.add_good(N1, "COPPER", "IMPORT", price=910, volume=10, sell=900)
    return server


def deep_cache(store: StateStore) -> SqlFetchCache:
    """As gate_cache, for three_systems, with every gate read."""
    cache, server = SqlFetchCache(store.engine), three_systems()
    if cache.reader.markets(HOME):
        return cache
    for system in (HOME, NB, FAR):
        found = [Waypoint.model_validate(server._waypoint_json(w)) for s, w in server.waypoints.items()
                 if s.startswith(system + "-")]
        cache.store(FetchWaypointsState(system=system, result=found, fetched_at=T0, total=len(found), complete=True))
    for system, gate, to in ((HOME, G1, [G2]), (NB, G2, [G1, G3]), (FAR, G3, [G2])):
        cache.store(FetchJumpGateState(system=system, waypoint=gate, result=JumpGate(symbol=gate, connections=to),
                                       fetched_at=T0))
    for market in markets_as_seen(server):
        system = "-".join(market.symbol.split("-")[:2])
        cache.store(FetchMarketState(system=system, waypoint=market.symbol, result=market, fetched_at=T0))
    return cache


def order(**kwargs) -> TradeState:
    return TradeState(**{"ship": "SHIP-1", "cross_system": True, "burn": False} | kwargs)


def ship_info(waypoint: str = A1) -> ShipInfo:
    return ShipInfo(symbol="SHIP-1", role="HAULER", frame="FRAME_LIGHT_FREIGHTER", system=HOME, waypoint=waypoint,
                    nav_status="DOCKED", fuel=400, fuel_capacity=400, cargo_capacity=40)


def test_reach_is_bounded_by_max_jumps_and_sums_the_jumps():
    reader = deep_cache(StateStore.in_memory()).reader
    assert set(trade_reach(reader, HOME, True, 1).vias) == {NB}
    reach = trade_reach(reader, HOME, True, 2)
    assert reach.vias == {NB: [G2], FAR: [G2, G3]}
    [deep] = [link for link in reach.links if link.systems == (HOME, FAR)]
    assert (deep.origin, deep.dest, deep.antimatter, deep.jumps) == (G1, G3, 10_000, 2)
    assert trade_reach(reader, HOME, False, 2).links == []
    assert remaining_via([G2, G3], HOME) == [G2, G3] and remaining_via([G2, G3], NB) == [G3]


def test_another_systems_quotes_only_sell_and_count_the_margin_less():
    cache = gate_cache(StateStore.in_memory())
    known = [q for system in (HOME, NB) for q in cached_quotes(cache.reader, system, None)]
    quotes = {(q.market, q.good): q for q in sell_only(known, HOME, 0.1)}
    assert quotes[B1, "COPPER"].listing == "EXPORT"
    assert (quotes[M1, "COPPER"].listing, quotes[M1, "COPPER"].sell_price) == ("IMPORT", 450)
    assert expected_sale(cache.reader, "COPPER", M1, 480, 0.1) == 450  # read since at 500
    assert expected_sale(cache.reader, "COPPER", M1, 400, 0.1) == 400


def test_a_route_elsewhere_is_taken_only_when_it_beats_the_home_one_after_the_margin():
    server = two_systems()
    server.add_good(A1, "ORE", "IMPORT", price=410, volume=10, sell=400)
    server.add_good(B1, "ORE", "EXPORT", price=50, volume=10)  # at home: 350 a unit, no jump
    cache = gate_cache(StateStore.in_memory())
    for market in markets_as_seen(server):
        if market.symbol.startswith(HOME):
            cache.store(FetchMarketState(system=HOME, waypoint=market.symbol, result=market, fetched_at=T0))
    context = JobContext(now=T0, cache=cache)
    assert trade_job(ship_info(), {"cross_system": True}, context) is not None
    best = _known_routes(order(), ship_info(), context)[0]
    assert (best.good, best.sell_market, best.via) == ("ORE", A1, [])


async def test_two_jumps_are_flown_one_at_a_time_and_it_is_crash_safe():
    server, store = three_systems(), StateStore.in_memory()
    final, _ = await run_actor(server, store, order(max_jumps=2, lookahead=1), cache=deep_cache)
    assert final.status is Status.DONE, final.last_error
    assert server.jumps == [("SHIP-1", G1, G2), ("SHIP-1", G2, G3)] and server.ships["SHIP-1"].location == N1
    assert final.sold == 30 and final.profit > 10_000
    await assert_crash_safe(three_systems, lambda: order(max_jumps=2, lookahead=1), cache=deep_cache)


async def test_looking_ahead_avoids_the_system_with_nothing_to_buy():
    # X1-DEEP pays 900 for COPPER and sells nothing; X1-NB pays 500 and has IRON that sells at home.
    final, _ = await run_actor(three_systems(), StateStore.in_memory(), order(), cache=deep_cache)
    assert final.status is Status.DONE, final.last_error
    assert [(r.good, r.sell_market) for r in final.history] == [("COPPER", M1)]


async def test_the_goods_are_sold_even_when_the_destination_price_collapsed():
    server, store = two_systems(), StateStore.in_memory()
    server.add_good(M1, "COPPER", "IMPORT", price=20, volume=10, sell=10)  # the cache still says 500
    final, _ = await run_actor(server, store, order(), cache=gate_cache)
    assert final.status is Status.DONE and final.sold == 30 and final.cargo == {}, final.last_error
    assert server.ships["SHIP-1"].location == M1


async def test_cross_system_can_be_switched_on_while_a_trade_pool_runs():
    server = two_systems()
    async with running_hq(server) as hq:
        seed_gates(hq.cache, server)
        op = await start_operation(hq, "trade", {"ship": ["SHIP-1"]})
        response = await hq.http.patch(f"/operations/{op}", json={"params": {"cross_system": True, "max_jumps": 2}})
        assert response.status_code == 200, response.text
        params = (await hq.http.get(f"/operations/{op}")).json()["params"]
        assert params["cross_system"] is True and params["max_jumps"] == 2


async def test_two_rounds_out_and_back_read_the_far_gate_once_and_are_crash_safe():
    def state():
        return order(rounds=2)
    final, _ = await run_actor(two_systems(), StateStore.in_memory(), state(), cache=gate_cache)
    assert final.rounds_done == 2 and final.asked_gates == [G2]
    await assert_crash_safe(two_systems, state, cache=gate_cache)
