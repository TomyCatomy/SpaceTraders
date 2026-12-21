"""Shared helpers of the scout tests."""
from datetime import timedelta

from harness.fake_server import FakeServer

WAYPOINTS = "/systems/X1-TEST/waypoints"


REFRESH = timedelta(minutes=15)


def market_get(waypoint: str) -> str:
    return f"GET {WAYPOINTS}/{waypoint}/market"


def world(drift: int = 0) -> FakeServer:
    """
    Markets M1 (0, 0), M2 (40, 0), M3 (80, 0) in a row, M4 (0, 300) far off; Z9 has no market.
    Probes (no fuel tank, speed 9): P1 at M1, P2 at M4. Each market trades IRON_ORE, drifting by `drift` per 10 min.
    """
    server = FakeServer()
    for symbol, x, y in [("X1-TEST-M1", 0, 0), ("X1-TEST-M2", 40, 0), ("X1-TEST-M3", 80, 0), ("X1-TEST-M4", 0, 300)]:
        server.add_waypoint(symbol, x, y)
        server.add_good(symbol, "IRON_ORE", price=100, drift=drift)
    server.add_waypoint("X1-TEST-Z9", 500, 500, sells_fuel=False)
    for ship, where in [("P1", "X1-TEST-M1"), ("P2", "X1-TEST-M4")]:
        server.add_ship(ship, where, status="IN_ORBIT", fuel=0, fuel_capacity=0, speed=9)
    return server


def shipyard_get(waypoint: str) -> str:
    return f"GET {WAYPOINTS}/{waypoint}/shipyard"


def world_with_shipyard() -> FakeServer:
    """`world()`, with a shipyard selling SHIP_PROBE at M2."""
    server = world()
    server.add_shipyard("X1-TEST-M2", "SHIP_PROBE", price=20_000)
    return server


GRID = "X1-GRID"


def grid_coords(columns: int = 4, rows: int = 3, spacing: int = 30) -> dict[str, tuple[int, int]]:
    """Markets X1-GRID-G<col><row> on a grid, `spacing` apart."""
    return {f"{GRID}-G{c}{r}": (c * spacing, r * spacing) for c in range(columns) for r in range(rows)}


def grid_world(probes: dict[str, str], columns: int = 4, rows: int = 3) -> FakeServer:
    """`grid_coords` markets of system X1-GRID (each trading IRON_ORE), and probes (speed 9) at the given markets."""
    server = FakeServer()
    for symbol, (x, y) in grid_coords(columns, rows).items():
        server.add_waypoint(symbol, x, y)
        server.add_good(symbol, "IRON_ORE", price=100)
    for ship, where in probes.items():
        add_probe(server, ship, where)
    return server


def add_probe(server: FakeServer, ship: str, where: str) -> None:
    server.add_ship(ship, where, status="IN_ORBIT", fuel=0, fuel_capacity=0, speed=9)
