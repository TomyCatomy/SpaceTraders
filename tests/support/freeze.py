"""Helpers of the frozen-market tests: a FakeServer whose markets are read on a schedule, as price history points."""
from datetime import timedelta
from types import SimpleNamespace

from harness.fake_server import FakeServer
from runtime.cache.reader_history import PricePoint

MARKETS = ["X1-TEST-M1", "X1-TEST-M2", "X1-TEST-M3", "X1-TEST-M4", "X1-TEST-M5"]


def drifting_world() -> FakeServer:
    """Five markets exporting IRON whose price rises 3 per 10 minutes (the fake's drift)."""
    server = FakeServer()
    for n, market in enumerate(MARKETS):
        server.add_waypoint(market, n, 0)
        server.add_good(market, "IRON", "EXPORT", price=100 + n, volume=10, drift=3)
    return server


def read_all(server: FakeServer) -> list[PricePoint]:
    """One read of every market now: the server's own prices (it advances its drift to the clock first)."""
    now = server.clock.now()
    prices = server.snapshot()["prices"]
    return [PricePoint(market=m, good=g, at=now, purchase_price=p, sell_price=p, trade_volume=10, supply="MODERATE",
                       activity="WEAK") for (m, g), p in prices.items()]


def sample(server: FakeServer, reads: int, every_minutes: float = 10.0) -> list[PricePoint]:
    """`reads` reads of all markets, each `every_minutes` after the last (or after the clock's start)."""
    points = []
    for _ in range(reads):
        server.clock.advance(every_minutes * 60)
        points += read_all(server)
    return points


def obs(server: FakeServer) -> SimpleNamespace:
    return SimpleNamespace(now=server.clock.now() + timedelta(seconds=1), system="X1-TEST")
