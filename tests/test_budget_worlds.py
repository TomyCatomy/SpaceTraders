"""The budget in FakeServer worlds: the old deadlock completes via trading; a contract and a ship order compete."""
from datetime import timedelta

from support.budget import FLOOR, budgeted, run_both, track_purchases, world
from support.buy_ships import MINER, sql_cache
from support.buy_ships import world as yard_world
from support.trade import order, seed
from support.trade import world as trade_world

from actors.buy_ships import BuyShipsState
from actors.contract_plan import ContractPlanState
from actors.supply import BuyGoodState
from actors.trade.lean import lean_terms
from harness.crash import assert_crash_safe, make_api
from runtime.actor import StepContext
from runtime.budget import Budget, BudgetTag, ClaimKind
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def test_lean_terms_only_below_reserve_plus_margin():
    assert lean_terms(100_000, 40_000, 500, 20_000) == (40_000, 500)  # plenty: as configured
    assert lean_terms(1_500, 40_000, 500, 20_000) == (0, 75)  # short: no reserve, profit scaled to the cash
    assert lean_terms(1_500, 40_000, 500, None) == (40_000, 500)  # off
    assert lean_terms(None, 40_000, 500, 20_000) == (40_000, 500)  # credits unknown


async def test_an_expensive_contract_is_accepted_and_trading_funds_it():
    server = world()
    after = track_purchases(server)
    final = await run_both(server)
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["contracts"]["C1"][:2] == (True, True)  # accepted at 1,500 against 2,400 of goods
    assert after[0] >= FLOOR  # the buyer stopped at the working cash ...
    assert final.earned > 0 and server.credits > 1_500  # ... trading compounded the cash, and the contract paid


async def test_the_plan_under_a_budget_is_crash_safe():
    report = await assert_crash_safe(world, lambda: ContractPlanState(ship="HAUL-1", borrow=0), working_cash=FLOOR)
    assert report.scenarios == report.expected_scenarios


async def test_a_buyer_under_a_budget_is_crash_safe():
    report = await assert_crash_safe(world, buyer, working_cash=0)
    assert report.scenarios == report.expected_scenarios


async def test_a_trader_under_a_budget_is_crash_safe():
    def make_world():
        return trade_world(credits=300)

    def cache(store):
        return seed(SqlFetchCache(store.engine), make_world())

    report = await assert_crash_safe(make_world, lambda: order(credit_reserve=40_000, rounds=1), cache=cache,
                                     working_cash=0)
    assert report.scenarios == report.expected_scenarios


async def test_a_lean_trader_with_a_budget_runs_with_little_cash():
    server = trade_world(credits=300)
    store = StateStore.in_memory()
    ctx = StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server),
                      budget=Budget(store.engine, server.clock))
    async with Supervisor(ctx, store) as supervisor:
        trader = order(credit_reserve=40_000, rounds=1)
        supervisor.add(trader)
        final = await supervisor.wait(trader.actor_id)
    assert final.status is Status.DONE and final.rounds_done == 1 and final.profit > 0
    assert ctx.budget.claims() == []  # the round's reservation is given back


def buyer(units: int = 10) -> BuyGoodState:
    tag = BudgetTag(kind=ClaimKind.CONTRACT, ref="C1", reason="contract C1 goods")
    return BuyGoodState(ship="HAUL-1", good="IRON_ORE", at="X1-TEST-B1", units=units, budget=tag)


async def test_contract_goods_win_the_cash_and_the_ship_order_waits():
    """60,000 credits: a contract's goods (30,000) are claimed first, so a 40,000 mining drone has to wait."""
    server = yard_world(credits=60_000)
    store = StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    budget.ask("contract:C1:x", ClaimKind.CONTRACT, 60_000, need=30_000, want=0, reason="contract C1 goods")
    ctx = StepContext(make_api(server.transport()), server.clock, cache=SqlFetchCache(store.engine), budget=budget)
    async with Supervisor(ctx, store) as supervisor:
        waiting = BuyShipsState(order={MINER: 1}, ship="SHIP-2", system="X1-TEST")
        supervisor.add(waiting)
        final = await supervisor.wait(waiting.actor_id)
        assert final.status is Status.DONE and final.bought == []
        assert "budget" in final.skipped[MINER] and "contract C1 goods" in final.skipped[MINER]
        assert server.credits == 60_000  # nothing was spent on the ship
        budget.release("contract:C1:x")  # the contract's goods are bought: the ship may have the cash
        again = BuyShipsState(order={MINER: 1}, ship="SHIP-2", system="X1-TEST")
        supervisor.add(again)
        final = await supervisor.wait(again.actor_id)
    assert [b.ship_type for b in final.bought] == [MINER] and server.credits == 20_000


async def test_a_ship_purchase_holds_its_credits_until_the_ship_is_bought():
    server = yard_world(credits=60_000)
    store = StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    ctx = StepContext(make_api(server.transport()), server.clock, cache=SqlFetchCache(store.engine), budget=budget)
    run = BuyShipsState(order={MINER: 1}, ship="SHIP-2", system="X1-TEST")
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(run)
        final = await supervisor.wait(run.actor_id)
    assert final.status is Status.DONE and [b.price for b in final.bought] == [40_000]
    assert budget.claims() == [] and server.credits == 20_000


async def test_the_ship_order_is_crash_safe_under_a_budget():
    report = await assert_crash_safe(lambda: yard_world(credits=60_000),
                                     lambda: BuyShipsState(order={MINER: 1}, ship="SHIP-2", system="X1-TEST"),
                                     cache=sql_cache, working_cash=0)
    assert report.scenarios == report.expected_scenarios


async def test_a_buyer_waits_while_a_higher_claim_holds_the_cash_and_buys_when_it_lets_go():
    server = world(credits=3_000)
    store = StateStore.in_memory()
    ctx = budgeted(server, store, working_cash=0)
    ctx.budget.ask("ship:other", ClaimKind.SHIP, 3_000, need=2_950, reason="a ship")  # holds 2,950 of 3,000
    start, handle = server.clock.now(), server.handle

    def let_go_later(request):
        if server.clock.now() - start >= timedelta(minutes=5):
            ctx.budget.release("ship:other")
        return handle(request)
    server.handle = let_go_later
    state = buyer()  # 600 credits; only 50 are free until then
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE and final.gained == 10 and final.budget_note is None
    assert ctx.budget.claims() == []
