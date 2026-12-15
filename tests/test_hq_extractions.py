"""HQ extraction routes: the running extractions' view, and ships added, removed and moved by role."""
from support.dispatcher import wait_for
from support.extraction import AST, FAR, seed, world
from support.hq import running_hq

PARAMS = {"sites": [{"extractor": "M1", "waypoint": AST, "store": "ST1"}], "transports": ["T1"]}


async def start(hq) -> str:
    seed(hq.cache)
    response = await hq.http.post("/ships/M1/assign", json={"job": "extraction", "params": PARAMS})
    assert response.status_code == 201, response.text
    return response.json()["actor_id"]


async def test_view_add_remove_and_move():
    async with running_hq(server=world()) as hq:
        actor_id = await start(hq)
        await wait_for(lambda: hq.supervisor.get(actor_id).sizing, limit=100_000)
        [view] = (await hq.http.get("/extractions")).json()
        assert view["actor_id"] == actor_id and view["sites"][0]["store"] == "ST1"
        assert [e["ship"] for e in view["sites"][0]["extractors"]] == ["M1"]
        assert view["transports_needed"]["sites"][AST]["needed"] >= 0

        add = await hq.http.post(f"/extractions/{actor_id}/ships", json={"role": "transport", "ships": ["ST2"]})
        assert add.status_code == 200 and add.json()["ships"] == ["ST2"], add.text
        surveyor = {"role": "surveyor", "ships": ["SV"], "site": AST}
        assert (await hq.http.post(f"/extractions/{actor_id}/ships", json=surveyor)).status_code == 200
        assert (await hq.http.get(f"/extractions/{actor_id}")).json()["sites"][0]["surveyor"] == "SV"
        move = await hq.http.post(f"/extractions/{actor_id}/ships/move", json={"ships": ["M1"], "waypoint": FAR})
        assert move.status_code == 200, move.text
        remove = await hq.http.post(f"/extractions/{actor_id}/ships/remove", json={"ships": ["ST2"]})
        assert remove.status_code == 200 and remove.json()["ships"] == ["ST2"], remove.text
        ships = {s["symbol"]: s["dispatcher"] for s in (await hq.http.get("/ships")).json()}
        assert ships["ST2"]["held"]
        view = (await hq.http.get(f"/extractions/{actor_id}")).json()
        assert "ST2" in view["released"] or view["leaving"]["ST2"] is None  # it had no leg yet: gone at once
        far = [e["ship"] for e in view["sites"][1]["extractors"]]
        assert view["leaving"].get("M1") == FAR or far == ["M1"]  # after its cycle
        # M1 leaving empties AST, which then winds down (its surveyor leaves, the site closes): timing-dependent
        assert FAR in [s["waypoint"] for s in view["sites"]]
        assert (await hq.http.post(f"/actors/{actor_id}/cancel")).status_code == 200


async def test_errors_map_to_http_statuses():
    async with running_hq(server=world()) as hq:
        actor_id = await start(hq)
        cases = [
            ("/extractions/nope/ships", {"role": "transport", "ships": ["ST2"]}, 404),
            (f"/extractions/{actor_id}/ships", {"role": "transport", "ships": ["NOPE"]}, 404),
            (f"/extractions/{actor_id}/ships", {"role": "transport", "ships": ["T1"]}, 409),
            (f"/extractions/{actor_id}/ships", {"role": "store", "ships": ["ST2"]}, 422),  # no site
            (f"/extractions/{actor_id}/ships", {"role": "pilot", "ships": ["ST2"]}, 422),  # request validation
            (f"/extractions/{actor_id}/ships/remove", {"ships": ["ST2"]}, 409),  # not in it
            (f"/extractions/{actor_id}/ships/move", {"ships": ["T1"], "waypoint": FAR}, 409),  # not an extractor
        ]
        for path, body, code in cases:
            response = await hq.http.post(path, json=body)
            assert response.status_code == code, (path, body, response.text)
        assert (await hq.http.get("/extractions/nope")).status_code == 404
        assert (await hq.http.post(f"/actors/{actor_id}/cancel")).status_code == 200
