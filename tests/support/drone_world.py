"""A world with a siphon drone and a mining drone for sale at the asteroid's yard, for the buy-entry tests."""
from support.extraction import A1, LASER, SIPHON
from support.sell_here import sell_here_world

AM = "X1-TEST-AM"  # a market beside the asteroid
DRONE, DIGGER = "SHIP_SIPHON_DRONE", "SHIP_MINING_DRONE"


def drone_world():
    server = sell_here_world()
    server.credits = 1_000_000
    server.add_waypoint(AM, 30, 45)
    server.add_good(AM, "IRON_ORE", "IMPORT", price=60, volume=10, sell=50)
    spec = dict(cargo_capacity=8, fuel_capacity=100, speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    server.add_shipyard(A1, DRONE, price=30_000, mounts=(SIPHON,), **spec)
    server.add_shipyard(A1, DIGGER, price=30_000, mounts=(LASER,), **spec)
    return server
