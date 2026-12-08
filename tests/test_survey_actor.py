"""SurveyWaypoint and the survey job."""
import asyncio
from datetime import timedelta

import pytest
from support.survey import A1, AST, COOLDOWN, FAR, GOLD, SURVEYOR, world

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.survey import SurveyState, SurveyWaypoint, pick_waypoint, survey_job
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.ship import Ship
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SYSTEM = "X1-TEST"


MARGIN = timedelta(seconds=1)  # StepContext.wait_margin


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def record_times(server: FakeServer) -> list[tuple[timedelta, str]]:
    start = server.clock.now()
    log: list[tuple[timedelta, str]] = []
    server.on_request = lambda call: log.append((server.clock.now() - start, call))
    return log


def waypoint(symbol: str, x: int, y: int, type: str, *traits: str) -> Waypoint:
    return Waypoint.model_validate({"symbol": symbol, "type": type, "x": x, "y": y, "traits": [
        {"symbol": t, "name": t, "description": t} for t in traits]})


def test_pick_waypoint_prefers_matching_traits_then_distance():
    waypoints = [waypoint("P", 0, 0, "PLANET", "MARKETPLACE"),
                 waypoint("COMMON", 10, 0, "ASTEROID", "COMMON_METAL_DEPOSITS"),
                 waypoint("STRIPPED", 5, 0, "ASTEROID", "COMMON_METAL_DEPOSITS", "STRIPPED"),
                 waypoint("ENG", 50, 0, "ENGINEERED_ASTEROID", "COMMON_METAL_DEPOSITS", "MINERAL_DEPOSITS"),
                 waypoint("GOLD", 90, 0, "ASTEROID_FIELD", "PRECIOUS_METAL_DEPOSITS")]
    assert pick_waypoint(waypoints, [], "P") == "COMMON"  # nearest that is not stripped
    assert pick_waypoint(waypoints, ["IRON_ORE"], "P") == "COMMON"
    assert pick_waypoint(waypoints, ["IRON_ORE", "QUARTZ_SAND"], "P") == "ENG"  # suggests both
    assert pick_waypoint(waypoints, ["GOLD_ORE"], "P") == "GOLD"
    assert pick_waypoint(waypoints[:1], ["GOLD_ORE"], "P") is None


async def test_travels_orbits_and_surveys_paced_by_the_cooldown():
    server = world()
    log = record_times(server)
    store = StateStore.in_memory()
    state = SurveyState(ship="SHIP-1", waypoint=AST, max_surveys=3)
    final, _ = await run_actor(server, store, state, cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.surveys_made == 3 and final.surveys_found == 3 and final.stop_reason == "made 3 survey request(s)"
    ship = server.ships["SHIP-1"]
    assert (ship.location, ship.status) == (AST, "IN_ORBIT")
    surveys = [(t, c) for t, c in log if c.endswith("/survey")]
    assert len(surveys) == 3
    assert surveys[1][0] - surveys[0][0] == COOLDOWN + MARGIN and surveys[2][0] - surveys[1][0] == COOLDOWN + MARGIN
    assert [c for _, c in log].count("POST /my/ships/SHIP-1/orbit") == 1  # undock once; the trip ends in orbit
    cached = SqlFetchCache(store.engine).reader.surveys(waypoint=AST, valid_at=server.clock.now())
    assert {v.signature for v in cached} == set(server.surveys)
    assert all(v.survey.to_api() == server.surveys[v.signature] for v in cached)


async def test_waits_out_a_cooldown_it_finds_and_skips_the_trip_when_there():
    server = world(status="IN_ORBIT")
    ship = server.ships["SHIP-1"]
    ship.location = AST
    ship.cooldown_until, ship.cooldown_total = server.clock.now() + timedelta(seconds=30), 70
    log = record_times(server)
    final, _ = await run_actor(server, StateStore.in_memory(), SurveyState(ship="SHIP-1", waypoint=AST, max_surveys=1))
    assert final.status is Status.DONE
    assert [c for _, c in log] == ["GET /my/ships/SHIP-1", "POST /my/ships/SHIP-1/survey"]
    assert log[1][0] == timedelta(seconds=30) + MARGIN


async def test_picks_the_waypoint_for_the_wanted_goods_and_stops_at_the_target():
    server = world()
    store = StateStore.in_memory()
    state = SurveyState(ship="SHIP-1", goods=["GOLD_ORE"], target_valid=3)
    final, _ = await run_actor(server, store, state, cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.waypoint == GOLD and server.ships["SHIP-1"].location == GOLD
    reader = SqlFetchCache(store.engine).reader
    now = server.clock.now()
    valid = reader.survey_count(waypoint=GOLD, goods=["GOLD_ORE"], valid_at=now + final.min_validity)
    assert valid >= 3 and final.surveys_made == len(server.surveys)
    assert reader.best_survey(GOLD, "GOLD_ORE", now) is not None
    assert reader.waypoint_yield(SYSTEM, "GOLD_ORE", now)[0].waypoint == GOLD

    # Started again, the target is already met: it stops without surveying.
    again, _ = await run_actor(server, store, SurveyState(ship="SHIP-1", goods=["GOLD_ORE"], target_valid=3),
                               cache=sql_cache)
    assert again.status is Status.DONE and again.surveys_made == 0 and "target 3" in again.stop_reason


async def test_counts_its_own_surveys_toward_the_target_without_a_cache():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), SurveyState(ship="SHIP-1", waypoint=AST,
                                                                            target_valid=2))
    assert final.status is Status.DONE and final.surveys_made == 2 and len(final.own) == 2


async def test_fails_permanently_without_a_surveyor_or_in_another_system():
    final, _ = await run_actor(world(mounts=[]), StateStore.in_memory(), SurveyState(ship="SHIP-1", waypoint=AST))
    assert final.status is Status.FAILED and final.failed_permanently and "no surveyor" in final.last_error
    final, _ = await run_actor(world(), StateStore.in_memory(), SurveyState(ship="SHIP-1", waypoint="X1-ELSE-Z"))
    assert final.status is Status.FAILED and "does not jump" in final.last_error


async def test_runs_until_cancelled():
    server = world()
    ctx = StepContext(make_api(server.transport()), server.clock)
    async with Supervisor(ctx, StateStore.in_memory()) as supervisor:
        state = SurveyState(ship="SHIP-1", waypoint=AST)
        supervisor.add(state)
        while len(server.surveys) < 5:
            server.clock.advance(1)
            await asyncio.sleep(0)
        await supervisor.cancel(state.actor_id)
        final = await supervisor.wait(state.actor_id)
    assert final.status is Status.CANCELLED and final.surveys_made >= 4


@pytest.mark.parametrize("cache", [None, sql_cache], ids=["no-cache", "sql-cache"])
async def test_survey_is_crash_safe_and_never_hits_the_cooldown(cache):
    worlds: list[FakeServer] = []

    def make_world() -> FakeServer:
        server = world()
        server.add_waypoint(FAR, 0, -40)
        conflicts = []
        handle = server.handle

        def counting(request):
            response = handle(request)
            if response.status_code == 409:
                conflicts.append(request.url.path)
            return response
        server.handle = counting
        server.conflicts = conflicts
        worlds.append(server)
        return server

    report = await assert_crash_safe(make_world, lambda: SurveyState(ship="SHIP-1", waypoint=AST, max_surveys=2),
                                     cache=cache)
    assert report.scenarios == 2 * report.reference_calls
    assert all(not w.conflicts for w in worlds), "a survey was sent during the cooldown"
    assert all(w.ships["SHIP-1"].location == AST for w in worlds)


def ship_info(mounts=SURVEYOR, system: str = SYSTEM, at: str = A1) -> ShipInfo:
    return ShipInfo(symbol="SHIP-1", role="SURVEYOR", frame="FRAME_DRONE", system=system, waypoint=at,
                    nav_status="IN_ORBIT", mounts=list(mounts))


def test_ship_info_knows_the_mounts():
    server = world()
    ship = Ship.model_validate(server._ship_json(server.ships["SHIP-1"]))
    info = ShipInfo.from_ship(ship)
    assert info.mounts == SURVEYOR and info.can_survey and info.model_dump()["can_survey"] is True
    old = ShipInfo.model_validate({k: v for k, v in info.model_dump().items() if k not in ("mounts", "can_survey")})
    assert old.mounts == [] and not old.can_survey  # a scan stored before mounts were recorded


async def test_survey_job_declines_when_enough_valid_surveys_are_cached():
    assert "survey" in JOBS and JOBS.get("survey").wants_context
    server = world()
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    now = server.clock.now()
    context = JobContext(now=now, cache=cache)
    assert survey_job(ship_info(mounts=["MOUNT_MINING_LASER_I"]), {"waypoint": AST}, context) is None
    assert survey_job(ship_info(), {"waypoint": "X1-ELSE-A"}, context) is None
    job = survey_job(ship_info(), {"waypoint": AST, "goods": ["IRON_ORE"], "target": 2, "max_surveys": 5}, context)
    assert job == SurveyState(ship="SHIP-1", waypoint=AST, goods=["IRON_ORE"], target_valid=2, max_surveys=5,
                              actor_id=job.actor_id)
    assert job.tree_claims() == {"ship:SHIP-1"}

    final, _ = await run_actor(server, store, job, cache=sql_cache)
    assert final.status is Status.DONE
    context = JobContext(now=server.clock.now(), cache=cache)
    assert survey_job(ship_info(), {"waypoint": AST, "goods": ["IRON_ORE"], "target": 2}, context) is None
    assert survey_job(ship_info(), {"waypoint": AST, "goods": ["GOLD_ORE"], "target": 2}, context) is not None
    assert survey_job(ship_info(), {"waypoint": AST, "target": None}, context) is not None  # until cancelled
    later = JobContext(now=server.clock.now() + timedelta(hours=2), cache=cache)  # all expired
    assert survey_job(ship_info(), {"waypoint": AST, "goods": ["IRON_ORE"], "target": 2}, later) is not None
    assert survey_job(ship_info(), {"waypoint": AST}, JobContext(now=now)) is not None  # no cache: cannot tell


async def test_survey_job_counts_at_the_waypoint_the_actor_would_pick():
    server = world()
    store = StateStore.in_memory()
    final, _ = await run_actor(server, store, SurveyState(ship="SHIP-1", goods=["IRON_ORE"], target_valid=2),
                               cache=sql_cache)
    assert final.status is Status.DONE and final.waypoint == AST  # the waypoint list is cached now
    context = JobContext(now=server.clock.now(), cache=SqlFetchCache(store.engine))
    assert survey_job(ship_info(), {"goods": ["IRON_ORE"], "target": 2}, context) is None
    assert survey_job(ship_info(), {"goods": ["GOLD_ORE"], "target": 2}, context) is not None  # GOLD has none


def test_survey_actor_is_registered():
    from runtime.actor import actor_for
    assert actor_for(SurveyState(ship="S")) is SurveyWaypoint
