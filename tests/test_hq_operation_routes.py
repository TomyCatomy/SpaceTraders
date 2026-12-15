"""HQ operation routes (step 5): pause, resume, stop, edit, and members by role; the old pool routes stay as aliases."""
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import HOLD
from support.dispatcher import B, wait_for
from support.hq import running_hq
from support.multi_ship import copies

import actors.stay  # noqa: F401  (registers the stay job)

SHAPE = {"ok", "error_kind", "code", "error", "fix", "blocked_by"}


async def start(hq, ships: list[str]) -> str:
    response = await hq.http.post("/pools", json={"template": HOLD, "ships": ships})  # the old route: still an alias
    assert response.status_code == 201, response.text
    pool_id = response.json()["actor_id"]
    await wait_for(lambda: set(ships) <= set(copies(hq.supervisor, pool_id)))
    return pool_id


async def states(hq) -> dict[str, str]:
    return {s["symbol"]: s["state"] for s in (await hq.http.get("/fleet/ships")).json()}


async def refused(hq, code: str, status: int, method: str, path: str, body=None):
    response = await hq.http.request(method, path, json=body)
    data = response.json()
    assert response.status_code == status and data["code"] == code, (path, body, response.text)
    assert SHAPE <= data.keys() and data["ok"] is False, data
    return data


async def test_pause_resume_and_stop_hold_the_ships():
    async with running_hq() as hq:
        op = await start(hq, ["SHIP-1"])
        assert (await hq.http.post(f"/operations/{op}/pause")).status_code == 200
        assert (await hq.http.get(f"/operations/{op}")).json()["status"] == "paused"
        assert (await hq.http.post(f"/operations/{op}/pause")).status_code == 200  # idempotent
        assert (await hq.http.post(f"/operations/{op}/resume")).status_code == 200
        assert (await hq.http.get(f"/operations/{op}")).json()["status"] == "running"

        response = await hq.http.delete(f"/operations/{op}")
        assert response.status_code == 200 and response.json()["ships"] == ["SHIP-1"], response.text
        assert (await hq.http.get(f"/operations/{op}")).json()["status"] == "stopped"
        assert (await states(hq))["SHIP-1"] == "held"
        assert (await hq.http.delete(f"/operations/{op}")).status_code == 200  # idempotent once stopped
        await refused(hq, "operation_finished", 409, "POST", f"/operations/{op}/pause")


async def test_stop_with_release_leaves_the_ships_idle_even_for_a_dispatcher_job():
    async with running_hq() as hq:
        pool = await start(hq, ["SHIP-1"])
        assert (await hq.http.delete(f"/operations/{pool}", params={"release": "true"})).status_code == 200
        await hq.settle()
        assert (await states(hq))["SHIP-1"] == "idle"
        stay = await hq.http.post("/ships/SHIP-2/assign", json={"job": "stay", "params": {"waypoint": B}})
        job = stay.json()["actor_id"]
        assert (await hq.http.delete(f"/operations/{job}", params={"release": "true"})).status_code == 200
        await hq.settle()
        assert (await states(hq))["SHIP-2"] == "idle"
        stay = await hq.http.post("/ships/SHIP-2/assign", json={"job": "stay", "params": {"waypoint": B}})
        assert (await hq.http.delete(f"/operations/{stay.json()['actor_id']}")).status_code == 200
        await hq.settle()
        assert (await states(hq))["SHIP-2"] == "held"


async def test_lifecycle_errors():
    async with running_hq() as hq:
        for method, path in [("POST", "/operations/nope/pause"), ("POST", "/operations/nope/resume"),
                             ("DELETE", "/operations/nope"), ("PATCH", "/operations/nope"),
                             ("GET", "/operations/nope/ships")]:
            await refused(hq, "unknown_operation", 404, method, path, {"title": "x"} if method == "PATCH" else None)
        # the dispatcher's own actor is no operation
        await refused(hq, "unknown_operation", 404, "POST", f"/operations/{hq.dispatcher.actor_id}/pause")


async def test_edit_title_and_labels_and_refuse_the_rest():
    async with running_hq() as hq:
        op = await start(hq, ["SHIP-1"])
        response = await hq.http.patch(f"/operations/{op}", json={"title": "Home pool", "labels": ["startup:trade"]})
        assert response.status_code == 200 and response.json()["title"] == "Home pool", response.text
        shown = (await hq.http.get(f"/operations/{op}")).json()
        assert shown["title"] == "Home pool" and shown["labels"] == ["startup:trade"]
        listed = (await hq.http.get("/operations", params={"include": "internal"})).json()
        assert [o["title"] for o in listed] == ["Home pool"]
        await refused(hq, "bad_params", 422, "PATCH", f"/operations/{op}", {"params": {"min_profit": 1}})
        await refused(hq, "unsupported", 501, "PATCH", f"/operations/{op}", {"target": {"ships": 3}})
        await refused(hq, "bad_params", 422, "PATCH", f"/operations/{op}", {})
        await refused(hq, "bad_params", 422, "PATCH", f"/operations/{op}", {"titel": "x"})


async def test_members_list_add_remove_and_the_old_route_sees_the_same_pool():
    async with running_hq() as hq:
        op = await start(hq, ["SHIP-1"])
        [member] = (await hq.http.get(f"/operations/{op}/ships")).json()
        assert member["ship"] == "SHIP-1" and member["state"] == "working" and member["location"]

        response = await hq.http.post(f"/operations/{op}/ships", json={"ships": ["SHIP-2"], "role": "ship"})
        assert response.status_code == 200 and response.json()["ships"] == ["SHIP-2"], response.text
        assert [m["ship"] for m in (await hq.http.get(f"/pools/{op}")).json()["ships"]] == ["SHIP-1", "SHIP-2"]

        response = await hq.http.post(f"/operations/{op}/ships/remove", json={"count": 1})
        assert response.status_code == 200 and response.json()["ships"] == ["SHIP-2"]
        assert (await states(hq))["SHIP-2"] == "held"
        assert (await hq.http.post(f"/operations/{op}/ships", json={"ships": ["SHIP-2"]})).status_code == 200
        response = await hq.http.delete(f"/operations/{op}/ships/SHIP-2", params={"release": "true"})
        assert response.status_code == 200 and response.json()["ships"] == ["SHIP-2"], response.text
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-2")["state"] == "idle")


async def test_move_between_operations():
    async with running_hq() as hq:
        first, second = await start(hq, ["SHIP-1"]), await start(hq, ["SHIP-2"])
        response = await hq.http.post(f"/operations/{first}/ships/move", json={"to": second, "ships": ["SHIP-1"]})
        assert response.status_code == 200 and response.json()["actor_id"] == second, response.text
        assert [m["ship"] for m in (await hq.http.get(f"/operations/{second}/ships")).json()] == ["SHIP-2", "SHIP-1"]
        await refused(hq, "unknown_operation", 404, "POST", f"/operations/{first}/ships/move",
                      {"to": "nope", "count": 1})
        await refused(hq, "bad_params", 422, "POST", f"/operations/{second}/ships/move", {"count": 1})  # no to, no site


async def test_member_errors_have_the_uniform_shape_and_point_at_the_new_routes():
    async with running_hq() as hq:
        one, other = await start(hq, ["SHIP-1"]), await start(hq, ["SHIP-2"])
        await refused(hq, "unknown_ship", 404, "POST", f"/operations/{one}/ships", {"ships": ["SHIP-9"]})
        await refused(hq, "ship_already_member", 409, "POST", f"/operations/{one}/ships", {"ships": ["SHIP-1"]})
        await refused(hq, "ship_not_member", 409, "POST", f"/operations/{one}/ships/remove", {"ships": ["SHIP-2"]})
        await refused(hq, "not_enough_ships", 409, "POST", f"/operations/{one}/ships/remove", {"count": 3})
        await refused(hq, "bad_params", 422, "POST", f"/operations/{one}/ships/remove", {"count": 1, "ships": ["S"]})
        await refused(hq, "bad_params", 422, "POST", f"/operations/{one}/ships", {"ships": []})
        await refused(hq, "bad_params", 422, "POST", f"/operations/{one}/ships", {"ships": ["SHIP-3"], "role": "pilot"})
        r = await refused(hq, "ship_in_operation", 409, "POST", f"/operations/{one}/ships", {"ships": ["SHIP-2"]})
        assert r["blocked_by"] == [other]
        assert [(f["method"], f["path"]) for f in r["fix"]] == [
            ("POST", f"/operations/{other}/ships/remove"), ("DELETE", f"/operations/{other}")]
        assert r["fix"][0]["body"] == {"ships": ["SHIP-2"]}


async def test_an_operation_that_takes_no_ships_refuses_with_a_code():
    async with running_hq() as hq:
        job = (await hq.http.post("/ships/SHIP-2/assign", json={"job": "stay", "params": {"waypoint": B}})).json()
        await refused(hq, "not_accepting_ships", 409, "POST", f"/operations/{job['actor_id']}/ships",
                      {"ships": ["SHIP-1"]})


def test_openapi_documents_the_operation_routes():
    from hq.app import create_app
    paths = create_app(services=lambda: None).openapi()["paths"]
    expected = {"/operations/{operation_id}": {"delete", "patch", "get"},
                "/operations/{operation_id}/pause": {"post"}, "/operations/{operation_id}/resume": {"post"},
                "/operations/{operation_id}/ships": {"get", "post"},
                "/operations/{operation_id}/ships/remove": {"post"}, "/operations/{operation_id}/ships/move": {"post"},
                "/operations/{operation_id}/ships/{ship}": {"delete"},
                "/operations/{operation_id}/sites": {"get"},
                "/operations/{operation_id}/sites/{waypoint}": {"patch", "delete"}}
    for path, methods in expected.items():
        assert methods <= set(paths[path]), path
