"""Site ranking, survey candidates, and the `extraction` and `survey_sites` jobs."""
import pytest
from support.extraction import A1, AST, FAR, GAS, LASER, SIPHON, SURVEYOR, SYSTEM, T0, seeded_cache, world

from actors.extraction import ExtractionState, Hauler, good_values, rank_sites, survey_candidates
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.sequence import SequenceState
from harness.crash import run_actor
from models.fleet.survey import Survey
from runtime.state import Status
from runtime.store import StateStore


def cache_with(surveys: list[list[str]] = ()):
    cache = seeded_cache(StateStore.in_memory())
    found = [Survey.model_validate({"signature": f"S{i}", "symbol": AST, "deposits": [{"symbol": d} for d in deps],
                                    "expiration": T0.replace(year=T0.year + 1).isoformat(), "size": "MODERATE"})
             for i, deps in enumerate(surveys)]
    cache.store_surveys(found, T0)
    return cache


def info(symbol: str, mounts: list[str], waypoint: str = A1, cargo: int = 8) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="EXCAVATOR", frame="FRAME_DRONE", system=SYSTEM, waypoint=waypoint,
                    nav_status="DOCKED", cargo_capacity=cargo, mounts=mounts)


def context(cache, leases=None) -> JobContext:
    return JobContext(now=T0, cache=cache, leases=leases or {})


def test_good_values_are_the_best_price_less_the_haul():
    values = good_values(cache_with().reader, SYSTEM, AST, Hauler(speed=15, capacity=40), time_value=2.0)
    assert set(values) - {"FUEL"} == {"IRON_ORE", "COPPER_ORE", "HYDROCARBON", "LIQUID_HYDROGEN"}  # no ICE_WATER
    assert 50 < values["IRON_ORE"] < 70 and values["COPPER_ORE"] > values["IRON_ORE"]
    free = good_values(cache_with().reader, SYSTEM, AST, Hauler(), time_value=0.0)
    assert free["IRON_ORE"] > values["IRON_ORE"]


def test_mining_sites_rank_by_their_surveys_and_unsurveyed_ones_come_last():
    reader = cache_with().reader
    assert [(r.waypoint, r.value_per_unit) for r in rank_sites(reader, SYSTEM, T0)] == [(AST, None), (FAR, None)]
    reader = cache_with([["COPPER_ORE", "IRON_ORE"], ["ICE_WATER", "ICE_WATER"]]).reader
    best = rank_sites(reader, SYSTEM, T0, yield_units=4)[0]
    assert best.waypoint == AST and best.surveys == 2 and best.value_per_unit > 0
    assert best.value_per_extraction == pytest.approx(best.value_per_unit * 4, abs=0.05)
    assert best.best_survey_value > best.value_per_unit and "ICE_WATER" not in best.values


def test_siphon_sites_rank_by_their_gases():
    ranks = rank_sites(cache_with().reader, SYSTEM, T0, mode="SIPHON")
    assert [r.waypoint for r in ranks] == [GAS] and ranks[0].value_per_unit > 0


def test_survey_candidates_are_the_asteroids_near_markets_not_surveyed_yet():
    assert survey_candidates(cache_with().reader, SYSTEM, T0, start=A1) == [AST]  # FAR is too far from markets
    assert survey_candidates(cache_with([["IRON_ORE"]]).reader, SYSTEM, T0, start=A1) == []
    assert survey_candidates(cache_with().reader, SYSTEM, T0, max_distance=1000) == [AST, FAR]


def test_the_survey_sites_job_tours_the_candidates():
    job = JOBS.get("survey_sites")
    state = job.build(info("SV", [SURVEYOR], cargo=0), {}, context(cache_with()))
    assert isinstance(state, SequenceState) and [s.waypoint for s in state.steps] == [AST]
    assert job.build(info("M1", [LASER]), {}, context(cache_with())) is None  # no surveyor
    assert job.build(info("SV", [SURVEYOR], cargo=0), {}, context(cache_with([["IRON_ORE"]]))) is None


async def test_a_survey_sites_run_caches_surveys_of_each_candidate():
    server = world()
    store = StateStore.in_memory()
    cache = seeded_cache(store)
    state = JOBS.get("survey_sites").build(info("SV", [SURVEYOR], cargo=0), {}, context(cache))
    final, _ = await run_actor(server, store, state, cache=lambda s: cache)
    assert final.status is Status.DONE, final.last_error
    assert cache.reader.survey_count(waypoint=AST, valid_at=server.clock.now()) == 1


SITES = {"sites": [{"extractor": "M1", "store": "ST1", "surveyor": "SV"}, {"extractor": "D1", "store": "ST2"}],
         "transports": ["T1"], "max_trips": 3}


def test_the_extraction_job_picks_the_sites_and_modes():
    job = JOBS.get("extraction")
    idle = {"M1": info("M1", [LASER]), "D1": info("D1", [SIPHON])}
    ctx = JobContext(now=T0, cache=cache_with([["COPPER_ORE", "IRON_ORE"]]), idle_ships=idle)
    state = job.build(idle["M1"], SITES, ctx)
    assert isinstance(state, ExtractionState) and state.max_trips == 3 and state.transports == ["T1"]
    assert [(s.waypoint, s.mode, s.surveyor) for s in state.sites] == [(AST, "MINE", "SV"), (GAS, "SIPHON", None)]
    assert job.build(info("X9", []), SITES, ctx) is None  # not one of the named ships
    assert job.build(idle["M1"], SITES, JobContext(now=T0, cache=ctx.cache, idle_ships=idle,
                                                   leases={"ship:T1": ["other"]})) is None


def test_the_extraction_job_declines_auto_without_surveys_and_rejects_bad_requests():
    job = JOBS.get("extraction")
    idle = {"M1": info("M1", [LASER]), "D1": info("D1", [SIPHON])}
    assert job.build(idle["M1"], SITES, JobContext(now=T0, cache=cache_with(), idle_ships=idle)) is None
    explicit = {**SITES, "sites": [{"extractor": "M1", "waypoint": AST}]}
    assert job.build(idle["M1"], explicit, JobContext(now=T0, cache=cache_with())).sites[0].waypoint == AST
    with pytest.raises(ValueError):
        job.build(idle["M1"], {"sites": []}, JobContext(now=T0))
    with pytest.raises(ValueError):
        job.build(idle["M1"], {"sites": [{"waypoint": AST}]}, JobContext(now=T0))
