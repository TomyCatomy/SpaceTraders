"""The minimal budget: contract buyers keep a floor unless a purchase completes the contract, trading runs lean."""
from support.budget import FLOOR, run_both, track_purchases, world
from support.trade import order, seed
from support.trade import world as trade_world

from actors.contract.batches import _batch
from actors.contract.state import ContractState
from actors.contract_plan import ContractPlanState
from actors.supply import BuyGoodState, DirectTradeSupplierState
from actors.supply.credits import floor_for
from actors.trade.lean import lean_terms
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def test_lean_terms_only_below_reserve_plus_margin():
    assert lean_terms(100_000, 40_000, 500, 20_000) == (40_000, 500)  # plenty: as configured
    assert lean_terms(1_500, 40_000, 500, 20_000) == (0, 75)  # short: no reserve, profit scaled to the cash
    assert lean_terms(10, 40_000, 500, 20_000) == (0, 1)
    assert lean_terms(1_500, 40_000, 500, None) == (40_000, 500)  # off
    assert lean_terms(None, 40_000, 500, 20_000) == (40_000, 500)  # credits unknown


def supplier(floor: int) -> DirectTradeSupplierState:
    return DirectTradeSupplierState(good="IRON_ORE", ship="HAUL-1", market="X1-TEST-B1", credit_floor=floor)


def test_only_a_batch_that_completes_the_contract_may_spend_below_the_floor():
    state = ContractState(contract_id="C1", suppliers=[supplier(FLOOR)], remaining={"IRON_ORE": 40})
    assert not _batch(state, 0, 15).completes and _batch(state, 0, 40).completes
    state.sampled = {"IRON_ORE": 25}  # 25 are on their way: 15 more finish it
    assert _batch(state, 0, 15).completes and not _batch(state, 0, 10).completes
    assert _batch(state, 0, 40).credit_floor == FLOOR  # the floor stays; BuyGood lifts it for the last lot


async def test_an_expensive_contract_is_accepted_and_trading_funds_it():
    server = world()
    after = track_purchases(server)
    final = await run_both(server)
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["contracts"]["C1"][:2] == (True, True)  # accepted at 1,500 against 2,400 of goods
    assert after[0] >= FLOOR  # the buyer stopped at the floor ...
    assert final.earned > 0 and server.credits > 1_500  # ... trading compounded the cash, and the contract paid


async def test_the_plan_with_a_floor_is_crash_safe():
    report = await assert_crash_safe(world, lambda: ContractPlanState(ship="HAUL-1", borrow=0, credit_floor=FLOOR))
    assert report.scenarios == report.expected_scenarios


async def test_a_lean_trader_runs_with_little_cash():
    server = trade_world(credits=300)
    final, _ = await run_actor(server, StateStore.in_memory(), order(credit_reserve=40_000, rounds=1),
                               cache=lambda store: seed(SqlFetchCache(store.engine), server))
    assert final.status is Status.DONE and final.rounds_done == 1 and final.profit > 0


async def test_a_trader_that_may_not_go_lean_finds_no_route_with_little_cash():
    server = trade_world(credits=300)
    final, _ = await run_actor(server, StateStore.in_memory(), order(credit_reserve=40_000, lean_margin=None),
                               cache=lambda store: seed(SqlFetchCache(store.engine), server))
    assert final.rounds_done == 0 and final.out_of_work() and "no trade route" in final.reason


def test_the_floor_is_lifted_only_for_a_purchase_that_pays_for_the_whole_batch():
    buy = BuyGoodState(ship="HAUL-1", good="IRON_ORE", at="X1-TEST-B1", units=24, credit_floor=FLOOR, completes=True,
                       start_held=0, held=0, price=40, credits=1_200)
    assert floor_for(buy) == 0  # 1,200 pays for all 24 (960): spend them
    buy.credits = 900
    assert floor_for(buy) == FLOOR
    buy.credits, buy.completes = 2_000, False
    assert floor_for(buy) == FLOOR
