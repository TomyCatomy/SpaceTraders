"""The flight cap: a site a ship that would work it needs longer than `site_flight_max` to fly to is not used."""
from support.extraction import AST, T0, seed
from support.extraction import world as extraction_world
from support.hq import serving_cache
from support.startup import A1, config, hooks, options
from support.startup_far import FAR_AST, far_world
from support.startup_obs import observation, progress
from test_startup_mining import NEAR, added, gas_only

from actors.extraction import SiteSpec, craft_of, flight_seconds, fuel_stations
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.trade import cached_coords
from models.fleet.ship import Ship
from runtime.cache import SqlFetchCache
from runtime.store import StateStore
from scripts.startup import Phase, run_startup
from scripts.startup.observe_survey import survey_limits
from scripts.startup.phases import mining
from scripts.startup.phases.extraction import extraction
from scripts.startup.sites import SiteChoice, SiteView, site_views

SYSTEM = "X1-TEST"


def seeded():
    server = extraction_world()
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), server)
    cache.note_ship(Ship.model_validate(server._ship_json(server.ships["SV"])), T0)
    return cache, "SV"


def seconds_to(cache, symbol: str, site: str) -> int:
    ship, reader = cache.reader.ship(symbol).value, cache.reader
    return flight_seconds(cached_coords(reader, SYSTEM), fuel_stations(reader, SYSTEM),
                          ship.nav.route.destination.symbol, site, craft_of(ship), ship.fuel.current)


async def test_the_views_mark_the_sites_the_whole_flight_to_which_is_too_long():
    cache, ship = seeded()
    seconds = seconds_to(cache, ship, AST)
    assert seconds > 0

    async def view(limit: int) -> SiteView:
        async with serving_cache(cache.reader, T0) as hq:
            return (await site_views(hq, SYSTEM, config(site_flight_max=limit), {"MINE": [ship]}))["MINE"]

    assert (await view(seconds)).within(AST) and not (await view(seconds - 1)).within(AST)
    assert (await view(seconds - 1)).far[AST] == (ship,)


def test_the_survey_tour_takes_only_sites_within_the_flight_cap():
    cache, ship = seeded()
    seconds = seconds_to(cache, ship, AST)
    info = ShipInfo(symbol=ship, role="SURVEYOR", frame="FRAME_DRONE", system=SYSTEM, waypoint=A1,
                    nav_status="DOCKED", mounts=["MOUNT_SURVEYOR_I"])
    job, context = JOBS.get("survey_sites"), JobContext(now=T0, cache=cache)
    assert [s.waypoint for s in job.build(info, {"within": seconds}, context).steps] == [AST]
    assert job.build(info, {"within": seconds - 1}, context) is None
    assert job.build(info, {"within": seconds - 1, "near": ship}, context) is None


def test_the_surveys_are_limited_to_the_flight_cap_with_or_without_miners():
    limits = {"within": 3600, "relocation": 8100}
    assert survey_limits(observation("FP"), config()) == limits
    assert survey_limits(observation("FPM"), config()) == {**limits, "near": "A-3"}


def test_no_site_in_range_is_waited_on_with_the_reason():
    view = SiteView([SiteChoice(FAR_AST, True)], [FAR_AST], [FAR_AST], crew=("A-3",), far={FAR_AST: ("A-3",)})
    obs = observation("FPMMVSHHH", surveys=1, sites={"MINE": view})
    action = extraction(obs, progress(Phase.EXTRACTION), config(), Phase.EXTRACTION)[-1]
    text = f"no mining site within a 3600 s flight of a fuel station and a relocation of 8100 s: {FAR_AST}"
    assert action.waiting and text in action.text


def test_the_idle_miners_join_the_first_site_when_no_other_is_in_range(monkeypatch):
    monkeypatch.setattr(mining, "plan_inputs", lambda *_: ["QUARTZ_SAND", "IRON_ORE"])
    view = SiteView([SiteChoice(NEAR, False, ("QUARTZ_SAND",))], [NEAR, FAR_AST], [NEAR, FAR_AST],
                    far={FAR_AST: ("A-3", "A-4")})
    done = dict(mode="MINE", store="A-7", surveyor="A-5", prefer_goods=["QUARTZ_SAND"], goods={"QUARTZ_SAND": "keep"})
    obs, op = gas_only(SiteSpec(waypoint=NEAR, extractors=["A-3"], **done), sites={"MINE": view})
    order = added(obs, op).command
    assert (order.site, order.ships) == (NEAR, ["A-4"])


async def test_a_run_whose_only_asteroid_is_too_far_mines_nothing_and_goes_on(tmp_path):
    server, store = far_world(reachable=False), StateStore.in_memory()
    done = await run_startup(options(tmp_path, site_flight_max=600), hooks(server, store))
    assert done.phase is Phase.DONE
    sites = [s for state in store.load() if state.kind == "extraction" for s in state.sites]
    assert FAR_AST not in [s.waypoint for s in sites]
    assert any("600 s flight" in d.text for d in done.decisions)
