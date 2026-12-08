"""Far extraction sites: the miner carries FUEL and keeps it, the surveyor drifts there, shuttles store and haul."""
from support.far_site import A1, FAR, far_extraction, far_seeded, far_world

from actors.extract import ExtractCargoState
from actors.mining import MineGoodState
from actors.survey import SurveyState
from harness.crash import assert_crash_safe, run_actor
from runtime.state import Status
from runtime.store import StateStore


def calls(server, ship: str, action: str) -> int:
    return sum(c == f"POST /my/ships/{ship}/{action}" for c in server.calls)


async def test_the_site_runs_far_out_and_no_leg_touches_the_escape_fuel():
    server = far_world()
    final, _ = await run_actor(server, StateStore.in_memory(), far_extraction(surveyor="SV", drift=True),
                               cache=far_seeded)
    assert final.status is Status.DONE, final.last_error
    assert final.trip_count == 1 and final.sold == {"IRON_ORE": 40} and final.trips[0]["site"] == FAR
    snap = server.snapshot()
    assert snap["ships"]["M1"][1] == FAR and ("FUEL", 2) in snap["cargo"]["M1"]  # kept for leaving
    assert snap["ships"]["ST1"][1] == FAR and snap["ships"]["SV"][1] == FAR
    assert snap["ships"]["T1"][1] == A1  # the transport came, took the yield and sold it at A1
    assert not any(c.endswith("/jettison") for c in server.calls)
    assert calls(server, "SV", "survey") >= 1


async def test_extract_cargo_keeps_the_fuel_aboard():
    server = far_world()
    state = ExtractCargoState(ship="M1", at=FAR, values={"IRON_ORE": 50.0})
    final, _ = await run_actor(server, StateStore.in_memory(), state)
    assert final.status is Status.DONE, final.last_error
    assert final.cargo.get("FUEL") == 2 and final.cargo.get("IRON_ORE", 0) == 8 and final.jettisoned == {}


async def test_mine_good_reaches_the_far_asteroid_with_cargo_fuel():
    server = far_world()
    final, _ = await run_actor(server, StateStore.in_memory(), MineGoodState(ship="M1", good="IRON_ORE", at=FAR,
                                                                             units=6))
    assert final.status is Status.DONE, final.last_error
    assert final.location == FAR and final.cargo.get("FUEL") == 2 and final.held >= 6


async def test_a_one_way_surveyor_drifts_there_and_surveys():
    server = far_world()
    final, _ = await run_actor(server, StateStore.in_memory(), SurveyState(ship="SV", waypoint=FAR, max_surveys=2,
                                                                           one_way=True))
    assert final.status is Status.DONE, final.last_error
    assert final.surveys_made == 2 and final.trip_seconds > 1000 and server.snapshot()["flight_modes"]["SV"] == "DRIFT"


async def test_far_site_actors_are_crash_safe():
    await assert_crash_safe(far_world, lambda: ExtractCargoState(ship="M1", at=FAR, values={"IRON_ORE": 50.0}))
    await assert_crash_safe(far_world, lambda: SurveyState(ship="SV", waypoint=FAR, max_surveys=1, one_way=True))
    await assert_crash_safe(far_world, lambda: MineGoodState(ship="M1", good="IRON_ORE", at=FAR, units=4))


async def test_the_far_site_is_crash_safe():
    await assert_crash_safe(far_world, lambda: far_extraction(surveyor="SV", drift=True), cache=far_seeded)
