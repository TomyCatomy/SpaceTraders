"""Shared helpers of the supply_market tests."""
from actors.supply_market import SupplyPlanState
from harness.crash import run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

A1, S1, D4 = "X1-TEST-A1", "X1-TEST-S1", "X1-TEST-D4"


def world(buy: int = 40, sell: int | None = 81, sell_step: int = 0, price_step: int = 0, ships: int = 1,
          credits: int = 100_000) -> FakeServer:
    """A1 (start) -- S1 (30, 0) exports IRON_ORE at `buy`, 15 per transaction -- D4 (60, 0) imports it, paying `sell`
    (falling by `sell_step` a sale). SHIP-1, ... (40-unit holds) wait at A1."""
    server = FakeServer(credits=credits)
    server.add_waypoint(A1, 0, 0)
    server.add_waypoint(S1, 30, 0)
    server.add_waypoint(D4, 60, 0)
    server.add_good(S1, "IRON_ORE", "EXPORT", price=buy, volume=15, price_step=price_step)
    server.add_good(D4, "IRON_ORE", "IMPORT", price=90, volume=15, sell=sell, sell_step=sell_step)
    for n in range(1, ships + 1):
        server.add_ship(f"SHIP-{n}", A1)
    return server


def plan(**kwargs) -> SupplyPlanState:
    kwargs.setdefault("ship", "SHIP-1")
    kwargs.setdefault("market", D4)
    kwargs.setdefault("good", "IRON_ORE")
    kwargs.setdefault("borrow", 0)
    return SupplyPlanState(**kwargs)


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


async def run(server: FakeServer, state: SupplyPlanState, cache=sql_cache) -> tuple[SupplyPlanState, StateStore]:
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, state, cache=cache)
    return final, store
