import pytest

from actors.navigate import NavigatePhase, NavigateState
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from runtime.state import Status
from runtime.store import StateStore


def world(status: str = "DOCKED", fuel: int = 400) -> FakeServer:
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)  # distance 50
    server.add_waypoint("X1-TEST-FAR", 3000, 4000)
    server.add_ship("SHIP-1", "X1-TEST-A1", status=status, fuel=fuel)
    return server


async def test_navigates_docks_and_refuels():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(),
                                   NavigateState(ship="SHIP-1", dest="X1-TEST-B2", refuel=True))
    assert final.status is Status.DONE
    assert server.snapshot()["ships"]["SHIP-1"] == ("DOCKED", "X1-TEST-B2", 400)
    assert server.calls == ["POST /my/ships/SHIP-1/orbit", "POST /my/ships/SHIP-1/navigate",
                            "POST /my/ships/SHIP-1/dock", "POST /my/ships/SHIP-1/refuel"]
    assert calls == 4


async def test_known_orbit_status_skips_orbit_call():
    server = world(status="IN_ORBIT")
    await run_actor(server, StateStore.in_memory(),
                    NavigateState(ship="SHIP-1", dest="X1-TEST-B2", dock=False, nav_status="IN_ORBIT"))
    assert server.calls == ["POST /my/ships/SHIP-1/navigate"]
    assert server.snapshot()["ships"]["SHIP-1"] == ("IN_ORBIT", "X1-TEST-B2", 350)


async def test_waits_for_arrival_without_polling():
    server = world()
    start = server.clock.now()
    await run_actor(server, StateStore.in_memory(), NavigateState(ship="SHIP-1", dest="X1-TEST-B2"))
    assert sum(call.startswith("GET") for call in server.calls) == 0
    assert (server.clock.now() - start).total_seconds() >= 15 + 50 * 25 / 30


async def test_unreachable_destination_fails_after_retries():
    server = world(fuel=10)
    final, _ = await run_actor(server, StateStore.in_memory(), NavigateState(ship="SHIP-1", dest="X1-TEST-FAR"))
    assert final.status is Status.FAILED
    assert final.phase is NavigatePhase.NAVIGATE
    assert "400" in final.last_error


async def test_resume_mid_transit_just_waits():
    server = world()
    store = StateStore.in_memory()
    server.ships["SHIP-1"].status = "IN_ORBIT"
    server.handle(__import__("httpx").Request("POST", "https://fake.test/v2/my/ships/SHIP-1/navigate",
                                              json={"waypointSymbol": "X1-TEST-B2"}))
    stale = NavigateState(ship="SHIP-1", dest="X1-TEST-B2", phase=NavigatePhase.NAVIGATE)
    store.save(stale)  # the process died before saving the navigate step
    server.calls.clear()
    final, _ = await run_actor(server, store, actor_id=stale.actor_id)
    assert final.status is Status.DONE
    assert server.calls == ["GET /my/ships/SHIP-1", "POST /my/ships/SHIP-1/dock"]


@pytest.mark.parametrize("refuel", [False, True])
@pytest.mark.parametrize("start", ["DOCKED", "IN_ORBIT"])
async def test_navigate_is_crash_safe(start, refuel):
    report = await assert_crash_safe(lambda: world(status=start),
                                     lambda: NavigateState(ship="SHIP-1", dest="X1-TEST-B2", refuel=refuel))
    assert report.scenarios == 2 * report.reference_calls > 0
