"""ScrapShip with no shipyard in the ship's system: it jumps to the nearest one through built gates."""
from support.jump import G1, G2, M2, T0, two_systems

from actors.fetch import FetchWaypointsState
from actors.scrap import ScrapShipState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

G3, Y3 = "X1-THIRD-G3", "X1-THIRD-Y1"


def one_jump() -> FakeServer:
    """SHIP-1 at home with COPPER aboard (B1 sells it); the only shipyard is at the neighbour's M2."""
    server = two_systems()
    server.add_shipyard(M2, "SHIP_PROBE")
    server.ships["SHIP-1"].cargo = {"COPPER": 5}
    return server


def two_jumps(third_built: bool = True) -> FakeServer:
    """The only shipyard is two jumps away: home -> X1-NB -> X1-THIRD."""
    server = two_systems()
    server.waypoints[G2].connections.append(G3)
    server.add_gate(G3, 0, 0, [G2], materials=None if third_built else {"FAB_MATS": (10, 0)})
    server.add_waypoint(Y3, 30, 0)
    server.add_shipyard(Y3, "SHIP_PROBE")
    return server


def scrap() -> ScrapShipState:
    return ScrapShipState(ship="SHIP-1")


async def run(server: FakeServer, **kwargs):
    final, _ = await run_actor(server, StateStore.in_memory(), scrap(), **kwargs)
    return final


async def test_sells_at_home_then_jumps_to_the_shipyard_next_door():
    server = one_jump()
    final = await run(server)
    assert final.status is Status.DONE, final.last_error
    assert server.jumps == [("SHIP-1", G1, G2)] and server.scrapped == ("SHIP-1",)
    assert final.waypoint == M2 and server.ships == {}


async def test_two_jumps_go_gate_by_gate():
    server = two_jumps()
    final = await run(server)
    assert final.status is Status.DONE, final.last_error
    assert server.jumps == [("SHIP-1", G1, G2), ("SHIP-1", G2, G3)] and final.waypoint == Y3


async def test_a_shipyard_behind_an_unbuilt_gate_is_not_reachable():
    server = two_jumps(third_built=False)
    final = await run(server)
    assert final.status is Status.FAILED and "no shipyard" in final.last_error
    assert server.jumps == [] and "SHIP-1" in server.ships


async def test_an_unbuilt_home_gate_reaches_nothing():
    server = one_jump()
    server.waypoints[G1].materials = {"FAB_MATS": (10, 0)}
    final = await run(server)
    assert final.status is Status.FAILED and "no shipyard" in final.last_error and server.jumps == []


async def test_cached_waypoints_cost_no_request_even_when_old():
    server = one_jump()

    def cache(store: StateStore) -> SqlFetchCache:
        cache = SqlFetchCache(store.engine)
        found = [Waypoint.model_validate(server._waypoint_json(w)) for s, w in server.waypoints.items()
                 if s.startswith("X1-NB-")]
        cache.store(FetchWaypointsState(system="X1-NB", result=found, total=len(found), complete=True,
                                        fetched_at=T0.replace(year=T0.year - 1)))
        return cache

    final = await run(server, cache=cache)
    assert final.status is Status.DONE, final.last_error
    assert "GET /systems/X1-NB/waypoints" not in server.calls[:server.calls.index("POST /my/ships/SHIP-1/jump")]


async def test_scrapping_in_another_system_is_crash_safe():
    await assert_crash_safe(one_jump, scrap, cache=lambda store: SqlFetchCache(store.engine))
