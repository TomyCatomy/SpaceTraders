"""An accepted contract never stalls on price, and the profit check before accepting is recorded, never waited on
(actors/contract_plan/limits.py, margin.py; actors/contract/impact.py soft limits)."""
from datetime import timedelta
from types import SimpleNamespace

from support.contract import S1, order, trader
from support.contract import world as contract_world
from support.contract_plan import plan, world
from support.trade import T0, seed

import actors.contract.batches as contract_batches
from actors.contract_plan.margin import expected_margin
from actors.supply import trade_lease
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.contracts.contract import ContractOrder
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

D4, S2 = "X1-TEST-D4", "X1-TEST-S2"
NEGOTIATE = "POST /my/ships/SHIP-1/negotiate/contract"


def priced(make_world):
    """A cache factory: the world's prices known, as scouts would have read them (once per database)."""
    return lambda store: seed(SqlFetchCache(store.engine), make_world())


def paid(store: StateStore) -> list[int]:
    return [-e.amount // e.units for e in SqlFetchCache(store.engine).reader.ledger(limit=None)
            if e.kind == "PURCHASE" and e.good == "IRON_ORE"]


def thin_world() -> FakeServer:
    """C1 wants 60 IRON_ORE, sold cheapest at S2 (30, +5 a lot), and pays 1,900: about the goods' cost (1,800), so
    the old hard limit stopped buying at 31 after the first lot."""
    server = world(units=60, price_step=5)
    server.contracts["C1"].on_fulfilled = 900
    return server


async def test_a_price_above_the_old_cap_after_accepting_still_completes_the_contract():
    server, store = thin_world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, plan(contract_id="C1"), cache=priced(thin_world))
    assert final.status is Status.DONE, final.last_error
    assert server.contracts["C1"].fulfilled and final.delivered == 60
    assert max(paid(store)) > 31  # bought on, above the pacing limit
    assert final.expected_margin == 1_900 - 60 * 30 - 2 * 2 * 78 and final.accepted_at_loss


def unprofitable_offer() -> FakeServer:
    """No contract yet; the faction offers NEW: 30 IRON_ORE for 500, far below their cost (900 at S2)."""
    server = world(contract=False, price_step=2)
    server.contract("NEW", ("IRON_ORE", D4, 30), offer=True, on_accepted=0, on_fulfilled=500)
    return server


async def test_an_unprofitable_offer_is_accepted_and_its_margin_recorded():
    server, store = unprofitable_offer(), StateStore.in_memory()
    final, _ = await run_actor(server, store, plan(), cache=priced(unprofitable_offer))
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count(NEGOTIATE) == 1  # no decline endpoint, no second negotiation: it does this one
    assert server.contracts["NEW"].fulfilled
    assert final.expected_margin == 500 - 30 * 30 - 2 * 78 and final.accepted_at_loss


async def test_a_profitable_contract_is_not_marked_as_a_loss():
    server, store = world(units=30), StateStore.in_memory()
    final, _ = await run_actor(server, store, plan(contract_id="C1"), cache=priced(world))
    assert final.expected_margin == 6_000 - 30 * 30 - 2 * 78 and not final.accepted_at_loss


def test_the_margin_is_unknown_without_a_price():
    state = plan(on_accepted=100, on_fulfilled=1_000, cargo_capacity=40, sellers={"IRON_ORE": S1},
                 coords={S1: (30, 0), D4: (60, 0)})
    state.deliveries = [ContractOrder(tradeSymbol="IRON_ORE", destinationSymbol=D4, unitsRequired=50,
                                      unitsFulfilled=10)]
    assert expected_margin(state) is None
    state.prices_seen = {S1: {"IRON_ORE": 20}}
    assert expected_margin(state) == 1_100 - 40 * 20 - 1 * 2 * 30  # 40 units left: one hold
    state.sellers = {}  # no seller (it comes from extraction): nothing to pay here, no trip to count
    assert expected_margin(state) == 1_100


def sizes(state, ctx) -> list[int]:
    return [batch.units for _, batch in contract_batches._plan(state, ctx)[0]]


def test_a_soft_limit_sends_every_batch_needed_whatever_the_price():
    server, store = contract_world(ships=3), StateStore.in_memory()
    ctx = SimpleNamespace(cache=seed(SqlFetchCache(store.engine), contract_world()), clock=server.clock)
    ships = ["SHIP-1", "SHIP-2", "SHIP-3"]
    soft = order(*(trader(ship, pace_above=30) for ship in ships))  # IRON_ORE costs 40 at S1, above the limit
    soft.holds, soft.remaining = {ship: 40 for ship in ships}, {"IRON_ORE": 120}
    assert sizes(soft, ctx) == [40, 40, 40] and soft.waiting == {}  # full speed: nothing held back
    soft.sampled_at = {trade_lease(S1, "IRON_ORE"): 40}  # a batch is on its way there: the others still go
    assert sizes(soft, ctx) == [40, 40, 40] and soft.waiting == {}
    soft.remaining = {"IRON_ORE": 60}
    assert sizes(soft, ctx) == [30, 30]  # over as few ships as can carry it
    hard = order(*(trader(ship, stop_above=30) for ship in ships), holds=soft.holds, remaining={"IRON_ORE": 120})
    assert sizes(hard, ctx) == [] and "IRON_ORE" in hard.waiting  # a hard limit waits, as before


def test_at_the_known_price_with_our_own_lot_on_top_a_contract_still_buys():
    # Live: IRON known at 276 = the limit; our last lot lifted it (price_now > 276), so units_under(...) == 0 and the
    # contract sat in PLAN, `after 0 more units`, even with an explicit max_unit_price of 330 (min of both was 276).
    server, store = contract_world(ships=2), StateStore.in_memory()
    cache = seed(SqlFetchCache(store.engine), contract_world())
    cache.note_ledger([{"key": "lot", "at": T0 + timedelta(seconds=1), "kind": "PURCHASE", "amount": -600,
                        "ship": "SHIP-9", "good": "IRON_ORE", "units": 15, "waypoint": S1, "actor_id": None,
                        "actor_kind": None}], T0)
    server.clock.advance(2)
    ctx, ships = SimpleNamespace(cache=cache, clock=server.clock), ["SHIP-1", "SHIP-2"]

    def contract(**limit):
        state = order(*(trader(ship, **limit) for ship in ships), remaining={"IRON_ORE": 80})
        state.holds = {ship: 40 for ship in ships}
        return state
    pinned = contract(max_unit_price=40)  # the hard limit at the known price: 0 units, as live
    assert sizes(pinned, ctx) == [] and "after 0 more units" in pinned.waiting["IRON_ORE"]
    assert sizes(contract(pace_above=40), ctx) == [40, 40]  # the default soft limit: every batch needed goes
    assert sum(sizes(contract(max_unit_price=60), ctx)) > 0  # an explicit higher limit is the one used


async def test_buying_above_the_old_cap_is_crash_safe():
    report = await assert_crash_safe(thin_world, lambda: plan(contract_id="C1"), cache=priced(thin_world))
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 20


async def test_accepting_an_unprofitable_offer_is_crash_safe():
    await assert_crash_safe(unprofitable_offer, plan, cache=priced(unprofitable_offer))
