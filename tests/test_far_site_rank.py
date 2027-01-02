"""Ranking far sites by reachability, and the far-site job params."""
from support.far_site import A1, FAR, LOST, W1, far_seeded, far_world, seed_far
from support.hq import running_hq
from support.prospects import cache_ship

from actors.extraction import Craft, extraction_job, rank_sites, site_access, survey_sites_job, within_reach
from actors.jobs import JobContext, ShipInfo
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

COORDS = {A1: (0, 0), W1: (70, 0), "X1-TEST-W2": (140, 0), FAR: (200, 0), LOST: (0, 300)}
MINER, SURVEYOR, SHUTTLE = Craft("M1", 9, 80, 15), Craft("SV", 9, 80, 0), Craft("T1", 15, 300, 40)


def test_site_access_by_ship():
    miner = site_access(COORDS, [A1], FAR, MINER)
    assert (miner.how, miner.fuel_units) == ("CARGO_FUEL", 2) and miner.seconds and miner.leave_seconds
    surveyor = site_access(COORDS, [A1], FAR, SURVEYOR)
    assert surveyor.how == "DRIFT" and surveyor.seconds > miner.seconds and surveyor.leave_seconds
    assert site_access(COORDS, [A1], FAR, SHUTTLE).how == "CRUISE"
    assert site_access(COORDS, [A1], W1, MINER).how == "CRUISE"
    lost = site_access(COORDS, [A1], LOST, MINER)
    assert (lost.how, lost.reachable) == ("DRIFT", False)  # 300 out, nothing on the way: only a drift gets there
    assert site_access(COORDS, [A1], LOST, Craft("SV", 9, 80, 0, drift=True)).reachable
    assert site_access(COORDS, [A1], LOST, SHUTTLE).how == "CRUISE"  # tank 300: topped up from the hold there


def test_unreachable_sites_rank_last():
    cache = far_seeded(StateStore.in_memory())
    ranks = rank_sites(cache.reader, "X1-TEST", far_world().clock.now(), crafts=[MINER, SURVEYOR])
    assert [(r.waypoint, r.reachable) for r in ranks] == [(FAR, False), (LOST, False)]  # the surveyor must drift
    surveyor = Craft("SV", 9, 80, 0, drift=True)
    ranks = rank_sites(cache.reader, "X1-TEST", far_world().clock.now(), crafts=[MINER, surveyor])
    assert [(r.waypoint, r.reachable) for r in ranks] == [(FAR, True), (LOST, False)]
    assert ranks[0].trip_seconds == max(a.seconds for a in ranks[0].access)
    plain = rank_sites(cache.reader, "X1-TEST", far_world().clock.now())
    assert plain[0].access == [] and plain[0].reachable is None


def context(cache) -> JobContext:
    return JobContext(cache=cache, now=far_world().clock.now())


def info(symbol: str, **kwargs) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="SURVEYOR", frame="FRAME_DRONE", system="X1-TEST", waypoint=A1,
                    nav_status="DOCKED", **kwargs)


def test_jobs_take_the_far_site_params():
    cache = far_seeded(StateStore.in_memory())
    tour = survey_sites_job(info("SV", mounts=["MOUNT_SURVEYOR_I"]), {"waypoints": [FAR], "one_way": True},
                            context(cache))
    assert [step.one_way for step in tour.steps] == [True]
    params = {"sites": [{"extractor": "M1", "mode": "MINE", "waypoint": FAR, "drift": True, "surveyor": "SV"}]}
    state = extraction_job(info("M1"), params, context(cache))
    assert state.sites[0].drift is True


async def test_hq_shows_how_each_ship_reaches_each_site():
    async with running_hq(server=far_world()) as hq:
        seed_far(hq.cache)
        params = {"ships": ["M1", "SV"], "drift": ["SV"]}
        sites = (await hq.http.get("/systems/X1-TEST/extraction-sites", params=params)).json()
        far = next(s for s in sites if s["waypoint"] == FAR)
        assert [(a["ship"], a["how"]) for a in far["access"]] == [("M1", "CARGO_FUEL"), ("SV", "DRIFT")]
        assert far["reachable"] is True and far["trip_seconds"] > 0


def test_the_survey_tour_leaves_out_what_the_surveyor_cannot_reach_unless_it_may_drift():
    server, cache = far_world(), far_seeded(StateStore.in_memory())
    cache_ship(cache, server, "SV", server.clock.now())
    surveyor = info("SV", mounts=["MOUNT_SURVEYOR_I"])
    assert within_reach(cache.reader, "X1-TEST", "SV", [FAR, LOST]) == []
    assert survey_sites_job(surveyor, {"drift": False}, context(cache)) is None  # all are beyond its tank
    tour = survey_sites_job(surveyor, {}, context(cache))  # drift is the default
    assert [(s.waypoint, s.one_way) for s in tour.steps] == [(FAR, True), (LOST, True)]
    given = survey_sites_job(surveyor, {"waypoints": [FAR]}, context(cache))  # named sites are taken as given
    assert [s.waypoint for s in given.steps] == [FAR]


def test_the_survey_tour_goes_to_what_the_surveyor_cruises_to_first():
    server, cache = far_world(), far_seeded(StateStore.in_memory())
    cache_ship(cache, server, "ST1", server.clock.now())  # a shuttle: tank 300, cruises to every site
    assert within_reach(cache.reader, "X1-TEST", "ST1", [FAR, LOST]) == [FAR, LOST]
    cache_ship(cache, server, "SV", server.clock.now())
    assert within_reach(cache.reader, "X1-TEST", "SV", [FAR, A1], one_way=True) == [A1, FAR]
    assert within_reach(cache.reader, "X1-TEST", "NOBODY", [FAR]) == [FAR]  # unknown to the cache: no judgement


def test_the_survey_tour_leads_with_the_quickest_flight_not_the_shortest_distance():
    server, dry = far_world(), "X1-TEST-DRY"
    server.add_asteroid(dry, 0, -180, ["GOLD_ORE"])  # nearer than FAR (200), but all of it is drifted
    cache = seed_far(SqlFetchCache(StateStore.in_memory().engine), server)
    cache_ship(cache, server, "SV", server.clock.now())
    surveyor = info("SV", mounts=["MOUNT_SURVEYOR_I"])
    tour = survey_sites_job(surveyor, {}, context(cache))
    assert [s.waypoint for s in tour.steps] == [FAR, dry, LOST]
    second = survey_sites_job(surveyor, {"share": [1, 2]}, context(cache))  # each surveyor leads with a quick one
    assert second.steps[0].waypoint == dry
