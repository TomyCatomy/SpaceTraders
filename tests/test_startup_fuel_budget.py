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
from scripts.common.api import HqClient, ShipInfo
from scripts.common.earning.trade_budget import ROUTES
from scripts.common.fuel_budget import fuel_target, keep_fuel_budget
from scripts.common.haul import HaulConfig
from scripts.expand.config import ExpandConfig
from scripts.startup.config import StartupConfig


def ship(symbol: str, frame: str, cargo: int, role: str = "TRANSPORT") -> ShipInfo:
    return ShipInfo(symbol=symbol, role=role, frame=frame, system="X1-H", waypoint="X1-H-A1", nav_status="DOCKED",
                    cargo_capacity=cargo)


def test_an_amount_per_ship_by_what_it_is():
    for cfg in (StartupConfig(), ExpandConfig()):
        assert (cfg.fuel_per_probe, cfg.fuel_per_ship, cfg.fuel_per_freighter) == (100, 1_000, 20_000)
    assert StartupConfig.from_dict({"fuel_budget": 50_000}).fuel_per_ship == 1_000  # an old report's key
    ships = [ship("P", "FRAME_PROBE", 0, "SATELLITE"), ship("S", "FRAME_SHUTTLE", 40),
             ship("F", "FRAME_BULK_FREIGHTER", 490), ship("C", "FRAME_FRIGATE", 300, "COMMAND")]
    assert fuel_target(ExpandConfig(), ships, 4, HaulConfig()) == 100 + 1_000 + 20_000 + 1_000
    assert fuel_target(ExpandConfig(), ships, 6, HaulConfig()) == 24_100  # two bought and not scanned yet
    assert fuel_target(ExpandConfig(), [], 0, HaulConfig()) == 0
    none = ExpandConfig(fuel_per_ship=0, fuel_per_probe=0, fuel_per_freighter=0)
    assert fuel_target(none, ships, 4, HaulConfig()) == 0


async def test_it_is_defined_and_removed_over_hq():
    async with running_hq(with_budget=True) as hq:
        client = HqClient("http://hq", transport=httpx.ASGITransport(app=hq.app))
        for target in (2_000, 5_000, 4_100):  # bought, then scrapped
            await keep_fuel_budget(client, target)
            spec = hq.budget.specs["fuel"]
            assert (spec.target, spec.funding, spec.routes) == (target, 10, [])
        await keep_fuel_budget(client, 0)
        await keep_fuel_budget(client, 0)  # none to remove: fine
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
