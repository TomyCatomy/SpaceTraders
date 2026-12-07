import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.survey import SurveyState, SurveyWaypoint, pick_waypoint, survey_job
from client.errors import PERMANENT_ERROR_CODES, SURVEY_UNUSABLE_CODES, error_code
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.ship import Ship
from models.fleet.survey import CreateSurveyResponse, Survey
from models.systems.waypoint import Waypoint
from runtime.actor import StepContext
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor

SYSTEM = "X1-TEST"
A1, AST, GOLD, FAR = "X1-TEST-A1", "X1-TEST-AST", "X1-TEST-GOLD", "X1-TEST-FAR"
SURVEYOR = ["MOUNT_SURVEYOR_I"]
MARGIN = timedelta(seconds=1)  # StepContext.wait_margin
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


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


def record_times(server: FakeServer) -> list[tuple[timedelta, str]]:
    start = server.clock.now()
    log: list[tuple[timedelta, str]] = []
    server.on_request = lambda call: log.append((server.clock.now() - start, call))
    return log


SURVEY_JSON = {
    "signature": "X1-DG43-B7-5A0C9F", "symbol": "X1-DG43-B7", "size": "MODERATE",
    "deposits": [{"symbol": "IRON_ORE"}, {"symbol": "IRON_ORE"}, {"symbol": "COPPER_ORE"}, {"symbol": "ICE_WATER"}],
    "expiration": "2026-12-07T10:33:07.123Z",
}


def survey_json(signature: str, waypoint: str, deposits: list[str], size: str, expiration: datetime) -> dict:
    return {"signature": signature, "symbol": waypoint, "deposits": [{"symbol": d} for d in deposits], "size": size,
            "expiration": expiration.isoformat(timespec="milliseconds").replace("+00:00", "Z")}


# --- models and client -----------------------------------------------------------------------------------------

def test_survey_model_keeps_the_raw_object_for_extraction():
    response = CreateSurveyResponse.model_validate({
        "cooldown": {"shipSymbol": "S", "totalSeconds": 70, "remainingSeconds": 69,
                     "expiration": "2026-12-07T09:34:17.000Z"},
        "surveys": [{**SURVEY_JSON, "futureField": 1}]})
    survey = response.surveys[0]
    assert survey.expiration == datetime(2026, 12, 7, 10, 33, 7, 123000, tzinfo=UTC)
    assert survey.goods() == ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "ICE_WATER"] and survey.share("IRON_ORE") == 0.5
    assert survey.to_api() == {**SURVEY_JSON, "futureField": 1}  # verbatim: timestamp text and unknown fields
    assert Survey.model_validate_json(survey.model_copy(deep=True).model_dump_json()).signature == survey.signature
    assert response.cooldown.remainingSeconds == 69


def test_survey_error_codes():
    assert SURVEY_UNUSABLE_CODES == {4220, 4221, 4224}
    assert 4222 in PERMANENT_ERROR_CODES and 4240 in PERMANENT_ERROR_CODES  # not surveyable / no surveyor
    assert 4000 not in PERMANENT_ERROR_CODES  # cooldown: wait and retry


async def test_client_creates_surveys_and_reads_the_cooldown():
    server = world(status="IN_ORBIT")
    server.ships["SHIP-1"].location = AST
    client = make_api(server.transport())
    assert await client.fleet.get_cooldown("SHIP-1") is None  # 204
    result = await client.fleet.create_survey("SHIP-1")
    assert len(result.surveys) == 1 and result.surveys[0].symbol == AST
    assert result.surveys[0].to_api() == server.surveys[result.surveys[0].signature]
    assert result.cooldown.expiration == server.clock.now() + COOLDOWN
    cooldown = await client.fleet.get_cooldown("SHIP-1")
    assert cooldown.remainingSeconds == 70 and cooldown.expiration == result.cooldown.expiration
    with pytest.raises(httpx.HTTPStatusError) as raised:
        await client.fleet.create_survey("SHIP-1")
    assert raised.value.response.status_code == 409 and error_code(raised.value) == 4000
    ship = await client.fleet.get_ship("SHIP-1")
    assert ship.cooldown.remainingSeconds == 70 and [m.symbol for m in ship.mounts] == SURVEYOR
    server.clock.advance(70)
    assert await client.fleet.get_cooldown("SHIP-1") is None


async def test_fake_server_survey_preconditions():
    server = world(mounts=[])
    server.add_ship("S2", AST, status="DOCKED", mounts=["MOUNT_SURVEYOR_II"])
    server.add_ship("S3", A1, status="IN_ORBIT", mounts=SURVEYOR)
    client = make_api(server.transport())
    for ship, code in [("SHIP-1", 4240), ("S2", 4223), ("S3", 4222)]:
        with pytest.raises(httpx.HTTPStatusError) as raised:
            await client.fleet.create_survey(ship)
        assert error_code(raised.value) == code
    await client.fleet.orbit("S2")
    assert len((await client.fleet.create_survey("S2")).surveys) == 2  # strength 2


# --- cache -----------------------------------------------------------------------------------------------------

T0 = datetime(2026, 1, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)


def seeded_cache() -> SqlFetchCache:
    cache = SqlFetchCache(StateStore.in_memory().engine)
    surveys = [
        survey_json("A-1", "X1-AB-A", ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"], "SMALL", T0 + HOUR),
        survey_json("A-2", "X1-AB-A", ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"], "LARGE", T0 + HOUR),
        survey_json("A-3", "X1-AB-A", ["IRON_ORE", "COPPER_ORE", "COPPER_ORE"], "LARGE", T0 + 2 * HOUR),
        survey_json("A-OLD", "X1-AB-A", ["IRON_ORE"], "LARGE", T0 - HOUR),  # expired
        survey_json("B-1", "X1-AB-B", ["IRON_ORE", "IRON_ORE", "IRON_ORE"], "SMALL", T0 + HOUR),
        survey_json("C-1", "X1-CD-C", ["IRON_ORE"], "LARGE", T0 + HOUR),  # another system
    ]
    cache.store_surveys([Survey.model_validate(s) for s in surveys], T0)
    return cache


def test_cache_stores_surveys_idempotently_and_losslessly():
    cache = seeded_cache()
    raw = survey_json("A-1", "X1-AB-A", ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"], "SMALL", T0 + HOUR)
    cache.store_surveys([Survey.model_validate(raw)], T0)  # again: same rows
    reader = cache.reader
    assert len(reader.surveys(valid_at=T0)) == 5
    view = reader.survey("A-1")
    assert view.survey.to_api() == raw and view.system == "X1-AB" and view.created_at == T0
    assert view.deposits == ["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"] and view.share("IRON_ORE") == 0.5


def test_cache_survey_queries_ignore_expired_surveys_and_filter():
    reader = seeded_cache().reader
    assert [v.signature for v in reader.surveys(waypoint="X1-AB-A", valid_at=T0)] == ["A-3", "A-2", "A-1"]
    assert [v.signature for v in reader.surveys(system="X1-AB", good="QUARTZ_SAND", valid_at=T0)] == ["A-2", "A-1"]
    assert [v.signature for v in reader.surveys(waypoint="X1-AB-A", valid_at=T0 + HOUR)] == ["A-3"]
    assert reader.survey_count(waypoint="X1-AB-A", valid_at=T0) == 3
    assert reader.survey_count(system="X1-AB", goods=["QUARTZ_SAND", "COPPER_ORE"], valid_at=T0) == 3
    assert reader.survey_count(system="X1-AB", goods=["GOLD_ORE"], valid_at=T0) == 0


def test_best_survey_ranks_by_share_then_size_then_expiration():
    reader = seeded_cache().reader
    assert reader.best_survey("X1-AB-A", "IRON_ORE", T0).signature == "A-2"  # 1/2, LARGE beats SMALL
    assert reader.best_survey("X1-AB-A", "COPPER_ORE", T0).signature == "A-3"  # 2/3
    assert reader.best_survey("X1-AB-A", "IRON_ORE", T0 + HOUR).signature == "A-3"  # the others expired
    assert reader.best_survey("X1-AB-A", "GOLD_ORE", T0) is None


def test_waypoint_yield_aggregates_per_waypoint():
    reader = seeded_cache().reader
    yields = reader.waypoint_yield("X1-AB", "IRON_ORE", T0)
    assert [(y.waypoint, y.surveys, y.deposits, y.best_signature) for y in yields] == [
        ("X1-AB-A", 3, 5, "A-2"), ("X1-AB-B", 1, 3, "B-1")]
    a, b = yields
    assert a.score == pytest.approx(0.5 * 1 + 0.5 * 3 + 1 / 3 * 3) and b.score == 1.0 and b.best_share == 1.0
    assert reader.waypoint_yield("X1-AB", "QUARTZ_SAND", T0)[0].waypoint == "X1-AB-A"
    assert reader.waypoint_yield("X1-AB", "GOLD_ORE", T0) == []


def test_drop_and_prune_surveys():
    cache = seeded_cache()
    assert cache.drop_survey("A-2") is True and cache.drop_survey("A-2") is False
    assert cache.reader.best_survey("X1-AB-A", "IRON_ORE", T0).signature == "A-1"
    assert cache.prune_surveys(T0) == 1  # A-OLD
    assert cache.reader.survey("A-OLD") is None and cache.reader.survey("A-1") is not None
    assert cache.prune_surveys(T0 + 2 * HOUR) == 4  # everything left
    assert cache.reader.waypoint_yield("X1-AB", "IRON_ORE", T0) == []


# --- picking a waypoint ----------------------------------------------------------------------------------------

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


# --- the actor -------------------------------------------------------------------------------------------------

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


# --- the job ---------------------------------------------------------------------------------------------------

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
