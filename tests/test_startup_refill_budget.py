"""Ship purchases the startup script orders are SHIP claims of the budget: reserve kept, contracts first."""
from support.buy_ships import MINER
from support.buy_ships import world as yard_world
from support.startup import config
from support.startup_obs import observation, pool, progress

from actors.buy_ships import BuyShipsState
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.budget import Budget, ClaimKind
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from scripts.startup.phases import decide
from scripts.startup.progress import Phase


def test_the_refill_orders_carry_the_reserve_the_budget_keeps_back():
    running = pool("A-3", "A-4", "A-5", "A-6")
    obs = observation("FPHHHHH", credits=300_000, running=[running], leased={"A-3", "A-4", "A-5", "A-6"})
    buys = [a for a in decide(Phase.EXTRACTION, obs, progress(Phase.EXTRACTION), config(trade_ships=5))
            if a.key.startswith("refill:")]
    assert [b.credit_reserve for b in buys[-1].command.buy] == [config().contract_reserve]


async def _run(credits: int, reserve: int, claim: int = 0) -> tuple[BuyShipsState, int]:
    server = yard_world(credits=credits)
    store = StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    if claim:
        budget.ask("contract:C1:x", ClaimKind.CONTRACT, credits, need=claim, want=0, reason="contract C1 goods")
    ctx = StepContext(make_api(server.transport()), server.clock, cache=SqlFetchCache(store.engine), budget=budget)
    order = BuyShipsState(order={MINER: 1}, ship="SHIP-2", system="X1-TEST", credit_reserve=reserve)
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(order)
        final = await supervisor.wait(order.actor_id)
    assert final.status is Status.DONE
    return final, server.credits


async def test_a_purchase_leaves_the_reserve_and_gives_way_to_a_contracts_claim():
    final, credits = await _run(60_000, reserve=30_000)  # 40,000 ship: 20,000 left < the reserve
    assert final.bought == [] and "budget" in final.skipped[MINER] and credits == 60_000
    final, credits = await _run(60_000, reserve=10_000, claim=30_000)  # the contract's goods come first
    assert final.bought == [] and credits == 60_000
    final, credits = await _run(60_000, reserve=10_000)
    assert len(final.bought) == 1 and credits == 20_000
