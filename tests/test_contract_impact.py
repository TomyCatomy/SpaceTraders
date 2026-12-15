"""Contracts and price impact: buyers stop above the contract's payment per unit, and FulfillContract sends no more
of them than can buy under that limit (actors/contract/impact.py, actors/contract_plan/limits.py)."""
from types import SimpleNamespace

import pytest
from support.contract import D4, S1, S2, batches, order, trader, world
from support.contract_plan import plan
from support.trade import seed

import actors.contract.batches as contract_batches
from actors.contract.progress import _poll
from actors.contract.state import ContractError, ContractPhase
from actors.contract_plan import build_suppliers
from actors.contract_plan.limits import unit_limits
from actors.supply import trade_lease
from harness.crash import assert_crash_safe, run_actor
from models.contracts.contract import ContractOrder
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.state import Status
from runtime.store import StateStore

SHIPS = ["SHIP-1", "SHIP-2", "SHIP-3"]


def priced_cache(store: StateStore) -> SqlFetchCache:
    """The contract world's prices known, as scouts would have read them (once per database)."""
    return seed(SqlFetchCache(store.engine), world())


def limited(units: int, limit: int = 46, ships: list[str] = SHIPS):
    state = order(*(trader(ship, stop_above=limit) for ship in ships))
    state.holds, state.remaining = {ship: 40 for ship in ships}, {"IRON_ORE": units}
    return state


def sizes(state, ctx) -> list[int]:
    return [batch.units for _, batch in contract_batches._plan(state, ctx)[0]]


def test_it_sends_only_as_many_buyers_as_the_price_limit_lets_buy():
    server, store = world(ships=3), StateStore.in_memory()
    ctx = SimpleNamespace(cache=priced_cache(store), clock=server.clock)
    state = limited(120)  # 40 a unit, the limit 46, 15 a lot, +5 % a lot
    assert sizes(state, ctx) == [23, 22]  # three lots (40 .. 44.1) stay under 46: two holds; the third stays home
    assert "after 45 more units" in state.waiting["IRON_ORE"]
    state.sampled_at = {trade_lease(S1, "IRON_ORE"): 30}  # running batches there will still buy 30 of them
    assert sizes(state, ctx) == [15]
    state.sampled_at = {trade_lease(S1, "IRON_ORE"): 45}
    assert sizes(state, ctx) == [] and "IRON_ORE" in state.waiting


def test_without_a_recent_price_one_buyer_goes_first():
    server, store = world(ships=3), StateStore.in_memory()
    ctx = SimpleNamespace(cache=priced_cache(store), clock=server.clock)
    server.clock.advance(2 * 3600)  # the known price is two hours old
    state = limited(120)
    assert sizes(state, ctx) == [40] and "one buyer goes first" in state.waiting["IRON_ORE"]
    state.sampled_at = {trade_lease(S1, "IRON_ORE"): 40}  # it is on its way: the others wait for what it reads
    assert sizes(state, ctx) == []
    unlimited = order(*(trader(ship) for ship in SHIPS), holds=state.holds, remaining={"IRON_ORE": 120})
    assert sizes(unlimited, ctx) == [40, 40, 40] and unlimited.waiting == {}


def test_held_back_units_wait_instead_of_failing_the_contract():
    state, ctx = order(), SimpleNamespace(clock=FakeClock())
    state.waiting = {"IRON_ORE": "IRON_ORE would pass 46/unit"}
    assert _poll(state, ctx) is ContractPhase.PLAN and state.busy_until == ctx.clock.now() + state.poll
    state.waiting = {}
    with pytest.raises(ContractError, match="cannot supply"):
        _poll(state, ctx)


async def test_a_climbing_price_sends_no_ship_in_vain_and_the_rest_waits_for_it_to_fall():
    server, store = world(units=70, price_step=2, drift=-2), StateStore.in_memory()
    final, _ = await run_actor(server, store, limited(0, ships=SHIPS[:2]), cache=priced_cache)
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and final.delivered == 70
    paid = [-e.amount // e.units for e in SqlFetchCache(store.engine).reader.ledger(limit=None)
            if e.kind == "PURCHASE" and e.good == "IRON_ORE"]
    assert max(paid) <= 46
    assert all(b.acquired > 0 for b in batches(store, final))  # every ship sent bought something


async def test_limited_buying_is_crash_safe():
    report = await assert_crash_safe(lambda: world(units=45), lambda: limited(0, ships=SHIPS[:2]),
                                     cache=priced_cache)
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 20


def test_contract_buyers_are_paced_by_the_payment_per_unit():
    state = plan(buyers=["BUY-1"])
    state.deliveries = [ContractOrder(tradeSymbol="IRON_ORE", destinationSymbol=D4, unitsRequired=30, unitsFulfilled=0),
                        ContractOrder(tradeSymbol="COPPER_ORE", destinationSymbol=D4, unitsRequired=10,
                                      unitsFulfilled=0)]
    state.sellers = {"IRON_ORE": S1, "COPPER_ORE": S2}
    state.prices_seen = {S1: {"IRON_ORE": 40}, S2: {"COPPER_ORE": 100}}
    state.on_accepted, state.on_fulfilled = 1_000, 3_400  # the goods cost 30 x 40 + 10 x 100 = 2,200; it pays twice
    assert unit_limits(state) == {"IRON_ORE": 80, "COPPER_ORE": 200}
    assert [s.pace_above for s in build_suppliers(state)] == [80, 80, 200, 200]  # soft: they never stop on price
    assert [s.stop_above for s in build_suppliers(state)] == [None] * 4
    assert build_suppliers(state)[0].price_limit() == (S1, 80) and build_suppliers(state)[0].soft_limit()
    state.max_unit_price = 300  # explicit: the one hard limit, even above the payment-based one
    hard = build_suppliers(state)
    assert [(s.stop_above, s.pace_above, s.max_unit_price) for s in hard] == [(None, None, 300)] * 4
    assert hard[0].price_limit() == (S1, 300) and not hard[0].soft_limit()
    state.max_unit_price = None
    state.on_fulfilled = 500  # it pays less than the goods cost: buy at the known prices, never above
    assert unit_limits(state) == {"IRON_ORE": 40, "COPPER_ORE": 100}
    state.on_fulfilled = 0  # a plan stored before the payment was kept
    assert unit_limits(state) == {}
    state.on_fulfilled, state.prices_seen = 3_400, {S1: {"IRON_ORE": 40}}  # COPPER_ORE's price is not known
    assert unit_limits(state) == {} and build_suppliers(state)[0].pace_above is None
