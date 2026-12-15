"""The fleet routes: `GET /fleet/ships[/{ship}]`, `POST /fleet/ships/hold|release`, and the old aliases."""
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import HOLD
from support.dispatcher import A, wait_for
from support.hq import running_hq

import actors.stay  # noqa: F401  (registers the stay job)


async def stays(hq, *ships: str) -> None:
    """A `stay` actor per ship (it never ends, so `running_hq`'s settle cannot wait for it)."""
    for ship in ships:
        assert (await hq.http.post("/actors", json={"kind": "stay", "ship": ship, "at": A})).status_code == 201
    await wait_for(lambda: all(hq.dispatcher.fleet_ship(s)["state"] == "working" for s in ships))


async def ships(hq, **params) -> dict[str, dict]:
    response = await hq.http.get("/fleet/ships", params=params)
    assert response.status_code == 200, response.text
    return {s["symbol"]: s for s in response.json()}


async def test_ships_are_listed_with_state_operation_role_and_place():
    async with running_hq() as hq:
        await stays(hq, "SHIP-1", "SHIP-2")
        listed = await ships(hq)
        assert set(listed) == {"SHIP-1", "SHIP-2"} and {s["state"] for s in listed.values()} == {"working"}
        one = listed["SHIP-1"]
        assert one["operation_kind"] == "station" and one["role"] == "ship" and one["location"]["waypoint"] == A
        operation = (await hq.http.get(f"/operations/{one['operation_id']}")).json()
        assert [m["ship"] for m in operation["ships"]] == ["SHIP-1"]
        assert one["fuel"]["capacity"] > 0 and one["nav"]["status"] and one["cargo"]["capacity"] >= 0
        detail = (await hq.http.get("/fleet/ships/SHIP-2")).json()
        assert detail == listed["SHIP-2"]
        assert (await hq.http.get("/fleet/ships/NOPE")).status_code == 404


async def test_hold_and_release_move_idle_ships_and_back():
    async with running_hq() as hq:  # no rules: both idle
        assert {s["state"] for s in (await ships(hq)).values()} == {"idle"}
        held = await hq.http.post("/fleet/ships/hold", json={"ships": ["SHIP-2"]})
        assert held.status_code == 200 and held.json()["ships"] == ["SHIP-2"]
        both = await ships(hq)
        assert [both[s]["state"] for s in ("SHIP-1", "SHIP-2")] == ["idle", "held"]
        assert both["SHIP-2"]["held_reason"] == "operator" and both["SHIP-1"]["held_reason"] is None
        assert both["SHIP-1"]["actions"] == [{"label": "hold it", "method": "POST", "path": "/fleet/ships/hold",
                                              "body": {"ships": ["SHIP-1"]}}]
        assert [s for s in await ships(hq, state="held")] == ["SHIP-2"]
        assert (await hq.http.post("/fleet/ships/hold", json={"ships": ["SHIP-2"]})).status_code == 200  # again
        assert (await hq.http.post("/fleet/ships/release", json={"ships": ["SHIP-2"]})).status_code == 200
        assert {s["state"] for s in (await ships(hq)).values()} == {"idle"}


async def test_a_working_ship_is_not_held_or_released_and_the_answer_names_the_fix():
    async with running_hq() as hq:
        pool = (await hq.http.post("/pools", json={"template": HOLD, "ships": ["SHIP-1"]})).json()["actor_id"]
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working")
        for verb in ("hold", "release"):
            response = await hq.http.post(f"/fleet/ships/{verb}", json={"ships": ["SHIP-1", "SHIP-2"]})
            body = response.json()
            assert response.status_code == 409 and body["code"] == "ship_in_operation" and not body["ok"]
            assert body["ships"] == ["SHIP-1"] and pool in body["error"]
            assert [f["path"] for f in body["fix"]] == [f"/operations/{pool}/ships/remove", f"/operations/{pool}"]
        assert (await ships(hq, state="idle")).keys() == {"SHIP-2"}  # nothing was held
        taken = await hq.http.post(body["fix"][0]["path"], json={"ships": ["SHIP-1"]})
        assert taken.status_code == 200, taken.text  # the offered fix works (and holds the ship)
        assert (await ships(hq))["SHIP-1"]["state"] == "held"


async def test_unknown_ships_and_empty_bodies_are_refused():
    async with running_hq() as hq:
        response = await hq.http.post("/fleet/ships/hold", json={"ships": ["SHIP-1", "NOPE"]})
        assert response.status_code == 404 and response.json()["ships"] == ["NOPE"]
        assert (await hq.http.post("/fleet/ships/release", json={"ships": []})).status_code == 422
        assert (await ships(hq, state="held")) == {}


async def test_the_old_ship_routes_still_work_and_agree():
    async with running_hq() as hq:
        assert (await hq.http.post("/ships/hold", json={"ships": ["SHIP-1"]})).status_code == 200
        assert (await ships(hq))["SHIP-1"]["state"] == "held"
        assert (await hq.http.post("/ships/release", json={"ships": ["SHIP-1"]})).status_code == 200
        assert (await ships(hq))["SHIP-1"]["state"] == "idle"
        assert {s["symbol"] for s in (await hq.http.get("/ships")).json()} == {"SHIP-1", "SHIP-2"}
