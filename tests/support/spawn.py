"""Shared helpers of the spawn tests."""
from harness.fake_server import FakeServer


def world(fuel: int = 400) -> FakeServer:
    server = FakeServer()
    for symbol, x, y in [("X1-TEST-A1", 0, 0), ("X1-TEST-B2", 30, 40), ("X1-TEST-C3", 60, 80),
                         ("X1-TEST-FAR", 3000, 4000)]:
        server.add_waypoint(symbol, x, y)
    server.add_ship("SHIP-1", "X1-TEST-A1", fuel=fuel)
    server.add_ship("SHIP-2", "X1-TEST-A1", fuel=fuel)
    return server
