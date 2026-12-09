"""The HQ allocation routes: pools and their ships, holds, and assigning a job by hand."""
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import HOLD
from support.dispatcher import B, C, wait_for
from support.hq import running_hq
from support.multi_ship import copies

import actors.stay  # noqa: F401  (registers the stay job)


async def start(hq, ships: list[str], **body) -> str:
    response = await hq.http.post("/pools", json={"template": HOLD, "ships": ships, **body})
    assert response.status_code == 201, response.text
    return response.json()["actor_id"]


async def test_start_a_pool_and_read_it():
    async with running_hq() as hq:
        pool_id = await start(hq, ["SHIP-1"])
        await wait_for(lambda: "SHIP-1" in copies(hq.supervisor, pool_id))
        [pool] = (await hq.http.get("/pools")).json()
        assert pool["actor_id"] == pool_id and [m["ship"] for m in pool["ships"]] == ["SHIP-1"]
        assert pool["ships"][0]["copy"]["kind"] == "test_pool_hold" and pool["ships"][0]["copy_actor_id"]
        assert [c["ship"] for c in pool["candidates"]] == ["SHIP-2"] and pool["candidates"][0]["free"]
        assert (await hq.http.get(f"/pools/{pool_id}")).json()["actor_id"] == pool_id
        assert (await hq.http.get("/pools/nope")).status_code == 404


async def test_add_remove_and_move_ships():
    async with running_hq() as hq:
        first = await start(hq, ["SHIP-1"])
        response = await hq.http.post(f"/pools/{first}/ships", json={"ships": ["SHIP-2"]})
        assert response.status_code == 200 and response.json()["ships"] == ["SHIP-2"]

        response = await hq.http.post(f"/pools/{first}/ships/remove", json={"count": 1})
        assert response.status_code == 200 and response.json()["ships"] == ["SHIP-2"]
        ships = {s["symbol"]: s["dispatcher"] for s in (await hq.http.get("/ships")).json()}
        assert ships["SHIP-2"]["held"] and ships["SHIP-2"]["held_by"] == []

        second = await start(hq, ["SHIP-2"])
        response = await hq.http.post(f"/pools/{first}/ships/move", json={"to_actor_id": second, "ships": ["SHIP-1"]})
        assert response.status_code == 200 and response.json()["actor_id"] == second
        assert [m["ship"] for m in (await hq.http.get(f"/pools/{second}")).json()["ships"]] == ["SHIP-2", "SHIP-1"]


async def test_errors_map_to_http_statuses():
    async with running_hq() as hq:
        pool_id = await start(hq, ["SHIP-1"])
        cases = [
            ("/pools/nope/ships", {"ships": ["SHIP-2"]}, 404),
            (f"/pools/{pool_id}/ships", {"ships": ["SHIP-9"]}, 404),
            (f"/pools/{pool_id}/ships", {"ships": ["SHIP-1"]}, 409),
            (f"/pools/{pool_id}/ships/remove", {"count": 3}, 409),
            (f"/pools/{pool_id}/ships/remove", {"count": 1, "ships": ["SHIP-1"]}, 422),  # request validation
            ("/pools", {"template": HOLD, "ships": ["SHIP-2"], "prerequisites": {"roles": ["HAULER"]}}, 422),
            ("/ships/SHIP-2/assign", {"job": "no_such_job"}, 422),
            ("/ships/SHIP-1/assign", {"job": "station", "params": {"waypoint": B}}, 409),
            ("/ships/SHIP-1/assign", {"job": "station", "params": {"waypoint": B}, "replace": True}, 409),  # pool
        ]
        for path, body, code in cases:
            response = await hq.http.post(path, json=body)
            assert response.status_code == code, (path, body, response.text)


async def test_hold_release_and_assign():
    async with running_hq() as hq:
        assert (await hq.http.post("/ships/hold", json={"ships": ["SHIP-1", "SHIP-2"]})).status_code == 200
        ships = {s["symbol"]: s["dispatcher"]["held"] for s in (await hq.http.get("/ships")).json()}
        assert ships == {"SHIP-1": True, "SHIP-2": True}
        assert (await hq.http.post("/ships/release", json={"ships": ["SHIP-1"]})).status_code == 200

        response = await hq.http.post("/ships/SHIP-2/assign", json={"job": "station", "params": {"waypoint": B}})
        assert response.status_code == 201 and response.json()["ships"] == ["SHIP-2"]
        await hq.settle()
        ships = {s["symbol"]: s["dispatcher"] for s in (await hq.http.get("/ships")).json()}
        assert not ships["SHIP-2"]["held"] and ships["SHIP-2"]["last_outcome"] == "station DONE"
        assert ships["SHIP-2"]["waypoint"] == B


async def test_assign_with_replace_cancels_the_ships_single_ship_actor_in_one_call():
    async with running_hq() as hq:
        first = await hq.http.post("/ships/SHIP-2/assign", json={"job": "stay", "params": {"waypoint": B}})
        assert first.status_code == 201, first.text
        response = await hq.http.post("/ships/SHIP-2/assign", json={
            "job": "station", "params": {"waypoint": C, "then": {"hold": True}}, "replace": True})
        assert response.status_code == 201, response.text
        assert response.json()["cancelled"] == [first.json()["actor_id"]]
        await wait_for(lambda: hq.dispatcher._dispatcher_state().held == ["SHIP-2"], limit=20_000)
        assert (hq.server.ships["SHIP-2"].location, hq.server.ships["SHIP-2"].status) == (C, "DOCKED")


def test_openapi_documents_the_allocation_routes():
    from hq.app import create_app
    paths = create_app(services=lambda: None).openapi()["paths"]
    for path in ["/pools", "/pools/{actor_id}", "/pools/{actor_id}/ships", "/pools/{actor_id}/ships/remove",
                 "/pools/{actor_id}/ships/move", "/ships/hold", "/ships/release", "/ships/{ship}/assign"]:
        assert path in paths
