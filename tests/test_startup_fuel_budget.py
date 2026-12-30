"""The fuel budget: the startup run keeps it over HQ, no funding request draws from it, and refuels never ask."""
from unittest.mock import patch

import httpx
from support.hq import running_hq
from support.travel import SHIP, line_world, travel

from harness.crash import make_api
from runtime.actor import StepContext
from runtime.budget import Budget, BudgetSpec, ClaimKind
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor
from scripts.common.api import HqClient
from scripts.common.earning.trade_budget import ROUTES
from scripts.common.fuel_budget import keep_fuel_budget
from scripts.expand.config import ExpandConfig
from scripts.startup.config import StartupConfig


async def test_it_is_an_amount_per_ship_defined_and_removed_over_hq():
    assert StartupConfig().fuel_per_ship == ExpandConfig().fuel_per_ship == 1_000
    assert StartupConfig.from_dict({"fuel_budget": 50_000}).fuel_per_ship == 1_000  # an old report's key
    async with running_hq(with_budget=True) as hq:
        client = HqClient("http://hq", transport=httpx.ASGITransport(app=hq.app))
        for ships in (2, 5, 4):  # bought, then scrapped
            await keep_fuel_budget(client, 1_000, ships, 100_000)
            spec = hq.budget.specs["fuel"]
            assert (spec.target, spec.funding, spec.routes) == (ships * 1_000, 10, [])
        await keep_fuel_budget(client, 1_000, 21, 22_535)  # a poor agent keeps the rest to trade with
        assert hq.budget.specs["fuel"].target == 5_633
        await keep_fuel_budget(client, 0, 4, 100_000)
        await keep_fuel_budget(client, 0, 4, 100_000)  # none to remove: fine
        assert hq.budget.specs == {}
        await client.close()


def test_trading_contracts_feeds_ships_and_the_gate_cannot_take_it():
    for kind in ClaimKind:
        budget = Budget(StateStore.in_memory().engine, FakeClock())
        budget.define(BudgetSpec(name="fuel", target=50_000, funding=10))
        budget.define(BudgetSpec(name="trading", target=500_000, routes=ROUTES))
        assert budget.room("k", kind, 80_000) <= 30_000, kind
        assert budget.ask("k", kind, 80_000, need=80_000, minimum=1).amount <= 30_000, kind
        budget.release("k")
        assert budget.room("k", kind, 40_000) == 0, kind
        assert budget.ask("k", kind, 40_000, need=1).amount == 0, kind


async def test_refuels_and_fuel_for_the_hold_never_ask_the_budget():
    server, store = line_world(), StateStore.in_memory()
    budget = Budget(store.engine, server.clock)
    budget.define(BudgetSpec(name="fuel", target=server.credits, funding=10))  # everything is held for fuel
    ctx = StepContext(make_api(server.transport()), server.clock, cache=SqlFetchCache(store.engine), budget=budget)
    state = travel(dest="X1-TEST-L4")
    refused = AssertionError("a refuel asked the budget")
    with patch.object(budget, "ask", side_effect=refused), patch.object(budget, "room", side_effect=refused):
        async with Supervisor(ctx, store) as supervisor:
            supervisor.add(state)
            final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count("POST " + SHIP + "/purchase") == 1  # FUEL into the hold
    assert server.calls.count("POST " + SHIP + "/refuel") == 3
    assert server.credits < 100_000 and budget.claims() == []
