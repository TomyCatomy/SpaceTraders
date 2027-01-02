"""The budget worlds: an expensive contract accepted with too little cash and a trader that must refill it (the live
deadlock), and a contract competing with a ship order for the cash."""
import httpx

from actors.contract_plan import ContractPlanState
from actors.trade import TradeState
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.budget import Budget, BudgetSpec
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from support.trade import A1, B1, seed
from support.trade import world as trade_world

FLOOR, UNITS = 1_000, 40  # the trade reserve the buyers keep; 40 IRON_ORE at 60 = 2,400 against 1,500 credits


def world(credits: int = 1_500) -> FakeServer:
    """The trade world (COPPER B1 -> S1, 70 a unit) plus IRON_ORE at B1 for 60 and contract C1 for it at A1 (offered,
    pays 3,000 on fulfilling): trader SHIP-1 and hauler HAUL-1 (40 hold) at A1."""
    server = trade_world(credits=credits)
    server.add_good(B1, "IRON_ORE", "EXPORT", price=60, volume=15)
    server.add_ship("HAUL-1", A1, cargo_capacity=40)
    server.contract("C1", ("IRON_ORE", A1, UNITS), on_fulfilled=3_000)
    return server


def track_purchases(server: FakeServer) -> list[int]:
    """Credits left after each of HAUL-1's purchases."""
    handle, after = server.handle, []

    def tracked(request: httpx.Request) -> httpx.Response:
        response = handle(request)
        if request.url.path.endswith("/my/ships/HAUL-1/purchase") and response.status_code < 300:
            after.append(server.credits)
        return response
    server.handle = tracked
    return after


def budgeted(server: FakeServer, store: StateStore, held: int = FLOOR) -> StepContext:
    """A context over `server` with the cache seeded and a budget holding `held` back (a budget nothing is routed
    to)."""
    budget = Budget(store.engine, server.clock)
    if held:
        budget.define(BudgetSpec(name="held", target=held))
    return StepContext(make_api(server.transport()), server.clock, cache=seed(SqlFetchCache(store.engine), server),
                       budget=budget)


async def run_both(server: FakeServer, held: int = FLOOR, lean_margin: int | None = 20_000):
    """The plan and a trading pool copy (rounds until no route pays); the trader is cancelled when the plan ends."""
    store = StateStore.in_memory()
    plan = ContractPlanState(ship="HAUL-1", borrow=0)
    trader = TradeState(ship="SHIP-1", rounds=None, lean_margin=lean_margin)
    async with Supervisor(budgeted(server, store, held), store) as supervisor:
        supervisor.add(plan)
        supervisor.add(trader)
        final = await supervisor.wait(plan.actor_id)
        await supervisor.cancel(trader.actor_id)
    return final
