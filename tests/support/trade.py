"""Shared helpers of the trade tests."""
from actors.fetch import FetchMarketState
from actors.trade import TradeState, market_quotes
from harness.fake_server import FakeServer
from models.systems.market import Market
from runtime.cache import SqlFetchCache
from runtime.clock import FakeClock
from runtime.store import StateStore

SYSTEM = "X1-TEST"


A1, B1, S1, S2 = "X1-TEST-A1", "X1-TEST-B1", "X1-TEST-S1", "X1-TEST-S2"


SHIP = "/my/ships/SHIP-1"


T0 = FakeClock().now()


def world(price_step: int = 0, sell_step: int = 0, credits: int = 100_000, cargo: dict[str, int] | None = None,
          ) -> FakeServer:
    """
    A1 (0, 0) start -- B1 (20, 0) exports COPPER at 50, 10 per transaction -- S1 (40, 0) imports it, pays 120.
    S2 (0, 30) pays 100 for it. Every waypoint is a market selling fuel at 72; the ship's hold takes 40 units.
    """
    server = FakeServer(credits=credits)
    for symbol, x, y in [(A1, 0, 0), (B1, 20, 0), (S1, 40, 0), (S2, 0, 30)]:
        server.add_waypoint(symbol, x, y)
    server.add_good(B1, "COPPER", "EXPORT", price=50, volume=10, price_step=price_step)
    server.add_good(S1, "COPPER", "IMPORT", price=130, volume=10, sell=120, sell_step=sell_step)
    server.add_good(S2, "COPPER", "IMPORT", price=110, volume=10, sell=100)
    server.add_ship("SHIP-1", A1)
    server.ships["SHIP-1"].cargo = dict(cargo or {})
    return server


def markets_as_seen(server: FakeServer) -> list[Market]:
    """Every market of `server` read as if a probe were there (prices included); `server` is left unchanged.
    Waypoints without a market (asteroids) are left out."""
    out = []
    for symbol in server.waypoints:
        probe = server.add_ship("PROBE-X", symbol, fuel=0, fuel_capacity=0)
        response = server._market({}, symbol)
        del server.ships[probe.symbol]
        if response.status_code == 200:
            out.append(Market.model_validate(response.json()["data"]))
    return out


def seed(cache: SqlFetchCache, server: FakeServer, at=T0) -> SqlFetchCache:
    """Put every market's prices into the cache, as a scout reading them at `at` would (once per database)."""
    if cache.reader.markets(SYSTEM):
        return cache
    for market in markets_as_seen(server):
        cache.store(FetchMarketState(system=SYSTEM, waypoint=market.symbol, result=market, fetched_at=at))
    return cache


def seeded_cache(store: StateStore) -> SqlFetchCache:
    return seed(SqlFetchCache(store.engine), world())


def order(**kwargs) -> TradeState:
    return TradeState(ship="SHIP-1", **kwargs)


def seen_quotes(server: FakeServer, at=T0) -> dict:
    """Every market's quotes of `server`, as a TradeState's own `quotes` (market -> good -> Quote) seen at `at`."""
    return {m.symbol: {q.good: q for q in market_quotes(m, at)} for m in markets_as_seen(server)}
