"""Ships parked far from every asteroid (at a shipyard): the flight cap is measured from the asteroid's fuel station,
and one longer relocation gets them there."""
from support.far_site import FAR, far_world, seed_far
from support.hq import running_hq, serving_cache
from support.prospects import cache_ship
from support.startup import config
from support.startup_obs import observation, progress

from actors.extraction import survey_blocker, survey_sites_job
from actors.extraction.relocation import approach_seconds
from actors.jobs import JobContext, ShipInfo
from actors.trade import cached_coords
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from scripts.startup import Phase
from scripts.startup.phases.extraction import extraction
from scripts.startup.sites import site_views

PARK = "X1-TEST-PARK"  # a shipyard 700 from the only fuel station near FAR
SURVEYOR = ["MOUNT_SURVEYOR_I"]


def parked():
    """`far_world` with a drone surveyor SP and miner MP parked at PARK, which sells fuel."""
    server = far_world()
    server.add_waypoint(PARK, -700, 0)
    for symbol, mounts, hold in (("SP", SURVEYOR, 0), ("MP", ["MOUNT_MINING_LASER_I"], 15)):
        server.add_ship(symbol, PARK, mounts=mounts, cargo_capacity=hold, fuel=80, fuel_capacity=80, speed=9,
                        frame="FRAME_DRONE")
    cache = seed_far(SqlFetchCache(StateStore.in_memory().engine), server)
    for symbol in ("SP", "MP"):
        cache_ship(cache, server, symbol, server.clock.now())
    assert PARK in cached_coords(cache.reader, "X1-TEST")
    return server, cache


def surveyor() -> ShipInfo:
    return ShipInfo(symbol="SP", role="SURVEYOR", frame="FRAME_DRONE", system="X1-TEST", waypoint=PARK,
                    nav_status="DOCKED", mounts=SURVEYOR)


def context(server, cache) -> JobContext:
    return JobContext(now=server.clock.now(), cache=cache)


def approach_seconds_of(cache) -> int:
    return approach_seconds(cache.reader, "X1-TEST", cache.reader.ship("SP").value, FAR)


def test_a_parked_surveyor_relocates_to_the_site_close_to_fuel():
    server, cache = parked()
    approach = approach_seconds_of(cache)
    within = 6000  # FAR is drifted to from A1 (200): under this, the whole way from PARK is not
    assert approach > within
    params = {"within": within, "near": "MP", "relocation": approach}
    tour = survey_sites_job(surveyor(), params, context(server, cache))
    assert [s.waypoint for s in tour.steps] == [FAR]
    short = {**params, "relocation": approach - 1}
    assert survey_sites_job(surveyor(), short, context(server, cache)) is None
    why = survey_blocker(surveyor(), short, context(server, cache))
    assert "within 6000 s of a fuel station" in why and f"{approach - 1} s from here" in why and "MP" in why


async def test_the_site_views_count_the_relocation_apart_from_the_flight_cap():
    server, cache = parked()
    approach = approach_seconds_of(cache)

    async def view(relocation: int):
        cfg = config(site_flight_max=6000, site_relocation_max=relocation)
        async with serving_cache(cache.reader, server.clock.now()) as hq:
            return (await site_views(hq, "X1-TEST", cfg, {"MINE": ["SP"]}))["MINE"]

    assert (await view(approach)).within(FAR) and not (await view(approach - 1)).within(FAR)
    assert (await view(approach)).station[FAR] <= 6000


def test_a_surveyor_that_gets_no_tour_is_named_with_the_reason():
    obs = observation("FPMMVSHHH", surveys=0, sites={})
    obs.survey_blocked = {"A-5": "no asteroid near a market still needs a survey"}
    action = extraction(obs, progress(Phase.EXTRACTION), config(), Phase.EXTRACTION)[-1]
    assert action.waiting and "no survey possible: A-5: no asteroid near a market" in action.text


async def test_hq_says_why_a_survey_tour_is_declined():
    async with running_hq(server=far_world()) as hq:
        await hq.settle()
        tour = (await hq.http.get("/fleet/ships/M1/survey-tour")).json()
        assert tour["takes"] is False and tour["reason"]
