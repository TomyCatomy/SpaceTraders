"""BuildGate with prices older than `price_max_age` (nobody scouts): bought at the old price."""
from datetime import timedelta

from support.gate import D44, F53, GATE, build, gate_world
from support.trade import T0, seed

from actors.build_gate import BuildGateState, choose_seller, plan_batches
from harness.crash import assert_crash_safe, run_actor
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

OLD = T0 - timedelta(hours=4)


def stale_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), gate_world(), at=OLD)


def planned(**kwargs) -> BuildGateState:
    state = build(**kwargs)
    state.gate, state.marketplaces = GATE, sorted([F53, D44, GATE])
    state.coords = {F53: (20, 0), D44: (0, 20), GATE: (20, 20)}
    state.sells = {F53: {"FAB_MATS": "EXPORT"}, D44: {"ADVANCED_CIRCUITRY": "EXPORT"}}
    state.holds = {ship: 40 for ship in state.all_ships()}
    state.remaining = {"FAB_MATS": 40, "ADVANCED_CIRCUITRY": 6}
    state.credits = 100_000
    return state


def test_an_old_price_is_planned_with_its_margin_and_the_rule_is_recorded():
    server, store = gate_world(), StateStore.in_memory()
    ctx = StepContext(None, server.clock, cache=stale_cache(store))
    state = planned()
    assert choose_seller(state, ctx, "FAB_MATS")[3] == "stale"
    batches = plan_batches(state, ctx)
    assert {(b.good, b.market, b.stop_above) for b in batches} == {("FAB_MATS", F53, 125)} and not state.waiting
    assert state.price_rules == {"FAB_MATS": "stale", "ADVANCED_CIRCUITRY": "stale"}


async def test_without_any_scouting_a_stale_price_still_builds_the_gate():
    server, store = gate_world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, build(), cache=stale_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.complete and final.supplied == 46


def test_with_no_price_at_all_it_waits_with_a_reason_unless_a_limit_is_given():
    server = gate_world()
    ctx = StepContext(None, server.clock, cache=SqlFetchCache(StateStore.in_memory().engine))
    state = planned()
    assert plan_batches(state, ctx) == [] and state.price_rules["FAB_MATS"] == "nearest"
    assert "no known price for FAB_MATS" in state.waiting["FAB_MATS"]
    state.max_unit_price = {"FAB_MATS": 300}
    [batch] = plan_batches(state, ctx)
    assert (batch.market, batch.stop_above) == (F53, 300) and state.price_rules["FAB_MATS"] == "nearest"


async def test_build_gate_on_stale_prices_is_crash_safe():
    report = await assert_crash_safe(lambda: gate_world(fab=(60, 40)), lambda: build(), cache=stale_cache)
    assert report.scenarios == report.expected_scenarios
