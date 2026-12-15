"""HQ: winding a site down, and the far-site option of adding and moving extractors."""
from support.dispatcher import wait_for
from support.extraction import AST, FAR, GAS, seed, world
from support.hq import running_hq

from runtime.state import Status

PARAMS = {"sites": [{"extractor": "M1", "waypoint": AST, "store": "ST1", "surveyor": "SV"}], "transports": ["T1"]}


async def start(hq) -> str:
    seed(hq.cache)
    response = await hq.http.post("/ships/M1/assign", json={"job": "extraction", "params": PARAMS})
    assert response.status_code == 201, response.text
    return response.json()["actor_id"]


async def test_removing_a_site_holds_its_ships_and_ends_the_extraction():
    async with running_hq(server=world()) as hq:
        actor_id = await start(hq)
        path = f"/extractions/{actor_id}/sites"
        assert (await hq.http.post(f"/extractions/nope/sites/{AST}/remove")).status_code == 404
        assert (await hq.http.post(f"{path}/{GAS}/remove")).status_code == 422  # no such site
        removed = await hq.http.post(f"{path}/{AST}/remove")
        assert removed.status_code == 200 and removed.json()["ships"] == ["M1", "ST1", "SV"], removed.text
        assert (await hq.http.post(f"{path}/{AST}/remove")).status_code in (409, 422)  # already winding down
        await wait_for(lambda: hq.supervisor.get(actor_id).status is Status.DONE, limit=200_000)
        view = (await hq.http.get(f"/extractions/{actor_id}")).json()
        assert view["sites"] == [] and set(view["released"]) >= {"M1", "ST1", "SV"}
        ships = {s["symbol"]: s["dispatcher"] for s in (await hq.http.get("/ships")).json()}
        assert all(ships[ship]["held"] for ship in ("M1", "ST1", "SV"))


async def test_far_sites_take_the_drift_option():
    async with running_hq(server=world()) as hq:
        actor_id = await start(hq)
        body = {"role": "extractor", "ships": ["D1"], "site": FAR, "mode": "MINE", "drift": False}
        refused = await hq.http.post(f"/extractions/{actor_id}/ships", json=body)
        assert refused.status_code == 422 and "drift" in refused.text, refused.text
        move = await hq.http.post(f"/extractions/{actor_id}/ships/move", json={"ships": ["M1"], "waypoint": FAR})
        assert move.status_code == 200, move.text
        view = (await hq.http.get(f"/extractions/{actor_id}")).json()
        assert [s["waypoint"] for s in view["sites"]] == [AST, FAR]
        assert (await hq.http.post(f"/actors/{actor_id}/cancel")).status_code == 200
