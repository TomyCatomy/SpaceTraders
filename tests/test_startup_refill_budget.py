"""Ship purchases the startup script orders are SHIP claims of the budget: contracts first."""
from support.buy_ships import MINER
from support.buy_ships import world as yard_world

from actors.buy_ships import BuyShipsState
from harness.crash import make_api
from runtime.actor import StepContext
from runtime.budget import Budget, ClaimKind
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


async def _run(credits: int, claim: int = 0) -> tuple[BuyShipsState, int]:
    server = yard_world(credits=credits)
    store = StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    if claim:
        budget.ask("contract:C1:x", ClaimKind.CONTRACT, credits, need=claim, want=0, reason="contract C1 goods")
    ctx = StepContext(make_api(server.transport()), server.clock, cache=SqlFetchCache(store.engine), budget=budget)
    order = BuyShipsState(order={MINER: 1}, ship="SHIP-2", system="X1-TEST")
    async with Supervisor(ctx, store) as supervisor:
        supervisor.add(order)
        final = await supervisor.wait(order.actor_id)
    assert final.status is Status.DONE
    return final, server.credits


async def test_a_purchase_gives_way_to_a_contracts_claim():
    final, credits = await _run(60_000, claim=30_000)  # the contract's goods come first: 30,000 left for a 40,000 ship
    assert final.bought == [] and "budget" in final.skipped[MINER] and credits == 60_000
    final, credits = await _run(60_000)
    assert len(final.bought) == 1 and credits == 20_000
