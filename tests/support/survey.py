"""Shared helpers of the survey tests."""
from datetime import timedelta

from harness.fake_server import FakeServer

A1, AST, GOLD, FAR = "X1-TEST-A1", "X1-TEST-AST", "X1-TEST-GOLD", "X1-TEST-FAR"


SURVEYOR = ["MOUNT_SURVEYOR_I"]


COOLDOWN = timedelta(seconds=70)  # FakeServer.survey_cooldown


def world(mounts=SURVEYOR, status: str = "DOCKED") -> FakeServer:
    """A1 market at (0, 0); AST, a common-metal asteroid at (30, 40); GOLD, a precious-metal one at (0, 200)."""
    server = FakeServer()
    server.add_waypoint(A1, 0, 0)
    server.add_asteroid(AST, 30, 40, ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"])
    server.add_asteroid(GOLD, 0, 200, ["GOLD_ORE", "SILVER_ORE"], type="ENGINEERED_ASTEROID",
                        traits=("PRECIOUS_METAL_DEPOSITS",))
    server.add_ship("SHIP-1", A1, status=status, mounts=list(mounts))
    return server
