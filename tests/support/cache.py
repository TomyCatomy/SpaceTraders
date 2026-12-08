"""Shared helpers of the cache tests."""
from datetime import UTC, datetime, timedelta

from actors.fetch import FetchMarketState
from harness.crash import make_api
from harness.fake_server import FakeServer
from models.systems.market import Market
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

T0 = datetime(2026, 1, 1, tzinfo=UTC)


HOUR = timedelta(hours=1)


def world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40, fuel_listed_as="exports")
    server.add_waypoint("X1-TEST-C3", 90, 0, sells_fuel=False, marketplace=False)
    server.add_ship("SHIP-1", "X1-TEST-A1", status="IN_ORBIT", fuel=50, fuel_capacity=100)
    return server


async def fetch(server: FakeServer, cache: SqlFetchCache, state):
    """Run one fetch actor with the cache, as an actor would through `Call`."""
    ctx = StepContext(make_api(server.transport()), server.clock, cache=cache)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        supervisor.add(state)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.DONE, final.last_error
    return final


def new_cache() -> SqlFetchCache:
    return SqlFetchCache(StateStore.in_memory().engine)


def market(symbol: str, *, exports=(), imports=(), exchange=(), prices: dict[str, tuple[int, int]] | None = None):
    """A Market as the API returns it; `prices` (good -> (purchase, sell)) only when a ship is there."""
    def items(goods):
        return [{"symbol": g, "name": g, "description": g} for g in goods]
    listing = {**{g: "EXPORT" for g in exports}, **{g: "IMPORT" for g in imports}, **{g: "EXCHANGE" for g in exchange}}
    data = {"symbol": symbol, "exports": items(exports), "imports": items(imports), "exchange": items(exchange)}
    if prices is not None:
        data["tradeGoods"] = [{"symbol": g, "type": listing[g], "tradeVolume": 10, "supply": "HIGH",
                               "purchasePrice": buy, "sellPrice": sell} for g, (buy, sell) in prices.items()]
    return Market.model_validate(data)


def store_market(cache: SqlFetchCache, result: Market, at: datetime, system: str = "X1-TEST"):
    cache.store(FetchMarketState(system=system, waypoint=result.symbol, result=result, fetched_at=at))
