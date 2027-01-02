"""Claiming unclaimed systems by the goods tradeable within reach, and reading their listings."""
from datetime import timedelta

from support.explore import A, B, C, H, explore, gate, market, sql_cache, world

from actors.explore import ExploreState, GateRec, ListingsState, SystemRec, frontier
from actors.explore.goods import good_values, listings, reach, ring
from actors.explore.graph import best
from harness.crash import assert_crash_safe, run_actor
from runtime.store import StateStore

ROWS = [("m1", "S", "IRON", "EXPORT", 100, 90, 10), ("m2", "T", "IRON", "IMPORT", 210, 200, 20),
        ("m3", "S", "FUEL", "EXPORT", 1, 1, 10), ("m4", "T", "FUEL", "IMPORT", 100, 90, 10),
        ("m5", "U", "GOLD", "EXPORT", None, None, None)]


def test_a_good_is_worth_its_spread_times_the_smaller_volume_and_reach_discounts_the_jumps():
    values = good_values(ROWS)
    assert values == {"IRON": (200 - 100) * 10}
    exports, imports = listings(ROWS)
    links = {"S": {"X"}, "X": {"S", "T"}, "T": {"X"}}
    assert ring(links, "S") == {"S": 0, "X": 1, "T": 2} and ring(links, "S", 1) == {"S": 0, "X": 1}
    assert reach("S", ring(links, "S"), values, exports, imports) == 1000 * 0.36
    assert reach("T", ring(links, "T"), values, exports, imports) == 1000 * 0.36  # an import, the other way
    assert reach("S", {"S": 0}, values, exports, imports) == 0


def claimed_h(**kwargs) -> ExploreState:
    """H claimed, A (1 market) and B (3 markets) next to it."""
    state = ExploreState(**kwargs)
    state.systems = {H: SystemRec(system=H, claimed_by="P1", depth=0, reached=True, mapped=True)}
    state.gates = {H: GateRec(gate=gate(H), built=True, links={A: gate(A), B: gate(B)}, markets=1),
                   A: GateRec(gate=gate(A), built=True, markets=1), B: GateRec(gate=gate(B), built=True, markets=3)}
    return state


def test_the_frontier_is_ordered_by_goods_and_the_setting_restores_markets():
    state = claimed_h(goods_scores={A: 9_000.0, B: 1_000.0}, goods_per_market=1_000.0)
    assert frontier(state) == [A, B] and best(state, {A: [A], B: [B]}) == A
    state.claim_order = "markets"
    assert frontier(state) == [B, A] and best(state, {A: [A], B: [B]}) == B


def test_a_system_not_listed_counts_its_markets_at_the_average():
    poor = claimed_h(goods_scores={A: 100.0}, goods_per_market=1_000.0)
    rich = claimed_h(goods_scores={A: 5_000.0}, goods_per_market=1_000.0)
    assert frontier(poor) == [B, A] and frontier(rich) == [A, B]  # B (3 markets, not listed) counts 3,000
    assert frontier(claimed_h()) == [B, A]  # nothing listed or priced yet: markets


def small():
    return world({H: [A, B], A: [H], B: [H]}, markets={B: 2})


async def test_the_listings_of_markets_not_cached_are_read_once_at_the_pace():
    server, store = small(), StateStore.in_memory()
    wanted = [market(B), f"{market(B)}2"]
    state = ListingsState(markets=wanted, every=timedelta(seconds=10))
    start = server.clock.now()
    final, _ = await run_actor(server, store, state, cache=sql_cache)
    assert final.done == 2 and not final.failed and server.clock.now() - start >= timedelta(seconds=20)
    assert set(sql_cache(store).reader.markets(B)) == set(wanted)
    calls = len(server.calls)
    await run_actor(server, store, ListingsState(markets=wanted, every=timedelta()), cache=sql_cache)
    assert len(server.calls) == calls  # from the cache


async def test_a_market_that_cannot_be_read_is_noted_and_the_rest_are_read():
    final, _ = await run_actor(small(), StateStore.in_memory(),
                               ListingsState(markets=[f"{C}-M", market(A)], every=timedelta()), cache=sql_cache)
    assert final.failed == [f"{C}-M"] and final.done == 2


async def test_reading_listings_is_crash_safe():
    def state():
        return ListingsState(markets=[market(A), market(B)], every=timedelta(seconds=10))
    report = await assert_crash_safe(small, state, cache=sql_cache)
    assert report.reference_calls >= 2


async def test_exploring_reads_the_listings_of_unclaimed_neighbours_and_none_in_markets_order():
    for order, expected in (("goods", 1), ("markets", 0)):
        server = small()
        state = ExploreState(probes=["P1"], handover=False, keep_scouting=False, max_systems=1, claim_order=order,
                             balance=False)
        final, store = await explore(server, state)
        assert len([a for a in store.load(kind="explore_listings")]) == expected, order
        assert bool(sql_cache(store).reader.markets(B)) == bool(expected)
        assert final.listing_child is None
