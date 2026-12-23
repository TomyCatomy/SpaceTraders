"""The routes that give the cached game data and calculations the startup script needs."""
from datetime import timedelta

from support.hq import running_hq

from actors.scout.plan import probes_for
from hq.settings import HQSettings


async def test_the_dispatcher_and_the_cached_ships_in_full():
    async with running_hq() as hq:
        await hq.settle()
        view = (await hq.http.get("/dispatcher")).json()
        assert view["ships"] and view["actor_id"] and view["now"] and "rules" in view["policy"]
        assert view["refused"] == {} or isinstance(view["refused"], dict)
        symbol = next(iter(view["ships"]))
        assert (await hq.http.get("/fleet/details", params={"ship": "NOPE"})).json() == []
        for found in (await hq.http.get("/fleet/details")).json():
            assert found["ship"]["engine"]["speed"] > 0 and found["fetched_at"]
        tour = await hq.http.get(f"/fleet/ships/{symbol}/survey-tour")
        assert tour.status_code == 200 and tour.json()["takes"] in (True, False)
        missing = await hq.http.get("/fleet/ships/NOPE/survey-tour")
        assert missing.status_code == 404 and missing.json()["code"] == "unknown_ship"


async def test_an_empty_cache_answers_empty():
    async with running_hq() as hq:
        for path in ("/contracts", "/ship-types/specs", "/systems/X1-AA/prices"):
            assert not (await hq.http.get(path)).json()
        times = await hq.http.get("/systems/X1-AA/flight-times", params={"ship": "NOPE", "site": "X1-AA-B1"})
        assert times.json() == []
        plan = await hq.http.get("/systems/X1-AA/scout-plan", params={"refresh": 600})
        assert plan.json() == {"markets": 0, "probes": 0, "rotation_seconds": 0.0}
        price = await hq.http.get("/goods/IRON/price-now", params={"market": "X1-AA-B1", "step": 0.05})
        assert price.status_code == 404 and price.json()["code"] == "not_cached"


async def test_the_ledger_and_waypoints_take_the_new_filters():
    async with running_hq() as hq:
        since = (hq.server.clock.now() - timedelta(hours=1)).isoformat()
        rows = await hq.http.get("/ledger", params={"since": since, "waypoint": "X", "actor_kind": "y", "offset": 3})
        assert rows.json() == [] and rows.headers["X-Cut"] == "false"
        assert (await hq.http.get("/price-history", params={"offset": 2})).json() == []
        assert (await hq.http.get("/systems/X1-AA/waypoints", params={"trait": "SHIPYARD"})).json() == []
        assert (await hq.http.get("/markets", params={"good": "IRON", "listing": "EXPORT"})).json() == []
        sites = await hq.http.get("/systems/X1-AA/extraction-sites", params={"order": "value"})
        assert sites.json() == []


def test_probes_for_takes_the_fewest_that_keep_the_refresh():
    coords = {f"M{i}": (i * 100, 0) for i in range(6)}
    assert probes_for({}, 600, 1, 5) == (0, 0.0)
    few, longest = probes_for(coords, 10**9, 1, 6)
    many, shorter = probes_for(coords, 1, 1, 3)
    assert few == 1 and many == 3 and shorter < longest


def test_the_game_url_is_a_setting():
    assert HQSettings.from_env({"HQ_GAME_URL": "http://test/v2", "HQ_ENV_FILE": "none"}).game_url == "http://test/v2"
    assert HQSettings.from_env({"HQ_ENV_FILE": "none"}).game_url.startswith("https://api.spacetraders.io")
