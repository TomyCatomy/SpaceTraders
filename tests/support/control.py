"""Shared helpers of the control tests."""
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime.actor import StepContext
from runtime.store import StateStore
from runtime.supervisor import Supervisor


def world() -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    server.add_ship("SHIP-2", "X1-TEST-A1")
    return server


def supervisor_for(server: FakeServer, store: StateStore) -> Supervisor:
    return Supervisor(StepContext(make_api(server.transport()), server.clock), store)
