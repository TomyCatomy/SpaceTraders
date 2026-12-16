"""HQ: winding a site down, and the far-site option of adding and moving extractors."""
from support.dispatcher import wait_for
from support.extraction import AST, FAR, GAS, SYSTEM, seed, world
from support.hq import running_hq, start_operation

from runtime.state import Status

CREW = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}],
        "surveyor": [{"ship": "SV", "site": AST}], "transport": ["T1"]}


async def start(hq) -> str:
    seed(hq.cache)
    return await start_operation(hq, "extraction", CREW)


async def test_removing_a_site_holds_its_ships_and_ends_the_extraction():
    async with running_hq(server=world()) as hq:
        actor_id = await start(hq)
        path = f"/operations/{actor_id}/sites"
        assert (await hq.http.delete(f"/operations/nope/sites/{AST}")).status_code == 404
        assert (await hq.http.delete(f"{path}/{GAS}")).status_code == 422  # no such site
        removed = await hq.http.delete(f"{path}/{AST}")
        assert removed.status_code == 200 and removed.json()["ships"] == ["M1", "ST1", "SV"], removed.text
        assert (await hq.http.delete(f"{path}/{AST}")).status_code in (409, 422)  # already winding down
        await wait_for(lambda: hq.supervisor.get(actor_id).status is Status.DONE, limit=200_000)
        assert set(hq.supervisor.store.get(actor_id).released) >= {"M1", "ST1", "SV"}
        ships = {s["symbol"]: s["state"] for s in (await hq.http.get("/fleet/ships")).json()}
        assert all(ships[ship] == "held" for ship in ("M1", "ST1", "SV"))


async def test_far_sites_take_the_drift_option():
    async with running_hq(server=world()) as hq:
        actor_id = await start(hq)
        body = {"role": "extractor", "ships": ["D1"], "site": FAR, "mode": "MINE", "drift": False}
        refused = await hq.http.post(f"/operations/{actor_id}/ships", json=body)
        assert refused.status_code == 422 and "drift" in refused.text, refused.text
        move = await hq.http.post(f"/operations/{actor_id}/ships/move", json={"ships": ["M1"], "site": FAR})
        assert move.status_code == 200, move.text
        sites = (await hq.http.get(f"/operations/{actor_id}/sites")).json()
        assert [s["waypoint"] for s in sites] == [AST, FAR]
        assert (await hq.http.delete(f"/operations/{actor_id}")).status_code == 200


async def test_the_site_ranking_pages_and_filters_by_type_and_surveys():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        url = f"/systems/{SYSTEM}/extraction-sites"
        every = [s["waypoint"] for s in (await hq.http.get(url)).json()]
        assert {AST, FAR} <= set(every)
        first = (await hq.http.get(url, params={"limit": 1})).json()
        rest = (await hq.http.get(url, params={"offset": 1})).json()
        assert [s["waypoint"] for s in [*first, *rest]] == every
        typed = (await hq.http.get(url, params={"type": "asteroid"})).json()
        assert typed and all(s["type"] == "ASTEROID" for s in typed)
        assert (await hq.http.get(url, params={"type": "GAS_GIANT"})).json() == []
        surveyed = {s["waypoint"] for s in (await hq.http.get(url, params={"has_surveys": True})).json()}
        unsurveyed = {s["waypoint"] for s in (await hq.http.get(url, params={"has_surveys": False})).json()}
        assert not surveyed & unsurveyed and surveyed | unsurveyed == set(every)
