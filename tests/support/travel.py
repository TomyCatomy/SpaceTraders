"""Shared helpers of the travel tests."""
from actors.travel import TravelState
from harness.fake_server import FakeServer

SHIP = "/my/ships/SHIP-1"


WAYPOINTS = "/systems/X1-TEST/waypoints"


def world(status: str = "DOCKED", fuel: int = 100, capacity: int = 100, fillers: int = 0) -> FakeServer:
    """
    A1 (start, sells fuel) -- 140 -- D4 (destination, no market): too far for a 100 tank.
    N3 sits on the straight line but its market only imports FUEL; B2 is a detour that sells it (as an export).
    G6, just past D4, sells fuel: D4's escape reserve is 10, so arriving there with 15 is fine. E5 is 375 from fuel.
    """
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 60, 30, fuel_listed_as="exports")
    server.add_waypoint("X1-TEST-N3", 70, 0, sells_fuel=False, marketplace=True)
    server.add_waypoint("X1-TEST-D4", 140, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-E5", 0, 400, sells_fuel=False)
    server.add_waypoint("X1-TEST-G6", 150, 0)
    for i in range(fillers):  # far away, no market: only make the waypoint list longer
        server.add_waypoint(f"X1-TEST-F{i}", 1000 + i, 1000, sells_fuel=False)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status, fuel=fuel, fuel_capacity=capacity)
    return server


def travel(dest: str = "X1-TEST-D4", **kwargs) -> TravelState:
    return TravelState(ship="SHIP-1", dest=dest, **kwargs)


def market(waypoint: str) -> str:
    return "GET " + WAYPOINTS + f"/X1-TEST-{waypoint}/market"


# Markets are read nearest the destination (D4) first.
GATHER = ["GET " + SHIP, "GET " + WAYPOINTS, market("G6"), market("N3"), market("B2"), market("A1")]


def line_world(cargo: dict[str, int] | None = None, fuel: int = 400) -> FakeServer:
    """
    A1 (fuel) -- 300 -- W1 -- 300 -- W2 -- 300 -- L4, tank 400, hold 40. Only A1 and T5 (a detour 120 off W2) sell
    fuel, and nothing else has a market. A1 -> T5 is 612: out of a tank's reach, so without cargo fuel there is no
    CRUISE route to L4.
    """
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-W1", 300, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-W2", 600, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-L4", 900, 0, sells_fuel=False)
    server.add_waypoint("X1-TEST-T5", 600, 120)
    server.add_ship("SHIP-1", "X1-TEST-A1", fuel=fuel, cargo=dict(cargo or {}))
    return server
