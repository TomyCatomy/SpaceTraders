"""The startup world with a far asteroid nearer the surveyor than the reachable one (the live X1-QN15-B18 case)."""
from harness.fake_server import FakeServer
from support.startup import AST, world

FAR_AST, NEAR_AST, FUEL_STOP, FUEL_STOP_2 = "X1-TEST-FAR", "X1-TEST-NEAR", "X1-TEST-W3", "X1-TEST-W4"


def far_world(reachable: bool = True) -> FakeServer:
    """
    `world()` without its asteroid, plus FAR_AST (0, 120): 110 from the nearest fuel (the shipyard Y2 at (0, 10)),
    beyond a drone's 80-fuel tank, and 110 from the surveyor's shipyard. With `reachable`, also the fuel stops W3
    (0, -60) and W4 (0, -115) and NEAR_AST (0, -125), 10 from W4 but 135 from the surveyor: the one site its ships
    reach, though the tour meets FAR_AST first.
    """
    server = world()
    server.survey_minutes = (600, 900)  # the controller's FakeClock ticks are far apart: surveys outlive the wait
    del server.waypoints[AST]
    server.add_asteroid(FAR_AST, 0, 120, ["IRON_ORE", "COPPER_ORE"])
    if reachable:
        server.add_waypoint(FUEL_STOP, 0, -60)
        server.add_waypoint(FUEL_STOP_2, 0, -115)
        server.add_asteroid(NEAR_AST, 0, -125, ["IRON_ORE", "COPPER_ORE"])
    return server
