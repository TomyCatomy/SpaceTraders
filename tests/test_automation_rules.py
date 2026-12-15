"""The automation routes (`/automation`): the switch, the rules one by one, and every refusal code."""
from support.dispatcher import B, wait_for, world
from support.hq import running_hq

import actors.stay  # noqa: F401  (registers the stay job)
from actors.dispatcher import DispatcherPolicy

SHAPE = {"ok", "error_kind", "code", "error", "fix", "blocked_by"}
STATION = {"name": "park", "match": {"ships": ["SHIP-2"]},
           "do": {"start": {"kind": "station", "params": {"waypoint": B}}}}


async def refused(hq, method: str, path: str, body, code: str, status: int):
    response = await hq.http.request(method, path, json=body)
    data = response.json()
    assert response.status_code == status and data["code"] == code and data["ok"] is False, (path, response.text)
    assert SHAPE <= data.keys(), data
    return data


async def test_the_switch_reads_and_patches():
    async with running_hq(world(ships=2)) as hq:
        first = (await hq.http.get("/automation")).json()
        assert first["enabled"] is True and first["rules"] == 0 and first["rescan_seconds"] is None
        response = await hq.http.patch("/automation", json={"enabled": False, "rescan_seconds": 30})
        assert response.status_code == 200 and response.json()["enabled"] is False
        assert (await hq.http.get("/automation")).json()["rescan_seconds"] == 30
        assert (await hq.http.patch("/automation", json={"rescan_seconds": None})).json()["rescan_seconds"] is None
        await refused(hq, "PATCH", "/automation", {}, "bad_params", 422)
        await refused(hq, "PATCH", "/automation", {"rescan_seconds": 0}, "bad_params", 422)
        await refused(hq, "PATCH", "/automation", {"enable": True}, "bad_params", 422)
        assert (await hq.http.post("/automation/rescan")).status_code == 202


async def test_a_rule_is_added_listed_changed_and_deleted():
    async with running_hq(world(ships=3)) as hq:
        response = await hq.http.post("/automation/rules", json=STATION)
        assert response.status_code == 201, response.text
        rule = response.json()
        assert response.headers["location"] == f"/automation/rules/{rule['id']}" and rule["id"]
        assert rule["enabled"] is True and rule["do"]["start"]["kind"] == "station" and rule["started"] == 0
        second = (await hq.http.post("/automation/rules", json={**STATION, "id": "mine", "position": 0})).json()
        assert [r["id"] for r in (await hq.http.get("/automation/rules")).json()] == ["mine", rule["id"]]
        assert (await hq.http.get(f"/automation/rules/{second['id']}")).json()["id"] == "mine"

        patched = await hq.http.patch("/automation/rules/mine", json={"enabled": False, "name": "off",
                                                                       "limits": {"max_per_hour": 2}})
        assert patched.json()["enabled"] is False and patched.json()["limits"]["max_per_hour"] == 2
        assert patched.json()["match"] == {"roles": [], "frames": [], "ships": ["SHIP-2"], "system": None,
                                           "min_cargo_capacity": None}
        assert (await hq.http.post("/automation/rules/order", json={"ids": [rule["id"], "mine"]})).status_code == 200
        assert [r["id"] for r in (await hq.http.get("/automation/rules")).json()] == [rule["id"], "mine"]
        assert (await hq.http.delete("/automation/rules/mine")).json()["ok"] is True
        assert [r["id"] for r in (await hq.http.get("/automation/rules")).json()] == [rule["id"]]
        assert (await hq.http.get("/automation")).json()["rules"] == 1


async def test_a_rule_that_starts_an_operation_is_its_origin():
    async with running_hq(world(ships=3)) as hq:
        rule = (await hq.http.post("/automation/rules", json={**STATION, "id": "park", "do": {
            "start": {"kind": "stay", "params": {"waypoint": B}}}})).json()
        await wait_for(lambda: hq.dispatcher.operations())
        [operation] = (await hq.http.get("/operations")).json()
        assert operation["origin"] == {"by": "rule", "rule_id": rule["id"]}
        assert operation["ships"][0]["ship"] == "SHIP-2"
        assert (await hq.http.get("/automation/rules/park")).json()["running"] == 1


async def test_every_refusal_has_its_code():
    async with running_hq(world(ships=2)) as hq:
        await hq.http.post("/automation/rules", json={**STATION, "id": "one"})
        for method, path in [("GET", "/automation/rules/nope"), ("DELETE", "/automation/rules/nope"),
                             ("POST", "/automation/rules/nope/preview")]:
            await refused(hq, method, path, None, "unknown_rule", 404)
        await refused(hq, "PATCH", "/automation/rules/nope", {"enabled": True}, "unknown_rule", 404)
        both = {"name": "x", "do": {"hold": True, "start": {"kind": "station"}}}
        await refused(hq, "POST", "/automation/rules", both, "bad_params", 422)  # not exactly one action
        await refused(hq, "POST", "/automation/rules", {"do": {"start": {"kind": "station"}}, "when": "never"},
                      "bad_params", 422)
        await refused(hq, "PATCH", "/automation/rules/one", {}, "bad_params", 422)
        await refused(hq, "PATCH", "/automation/rules/one", {"id": "two"}, "bad_params", 422)
        await refused(hq, "POST", "/automation/rules", {"do": {"start": {"kind": "no_such_job"}}}, "bad_rule", 422)
        await refused(hq, "POST", "/automation/rules", {**STATION, "id": "one"}, "bad_rule", 422)  # duplicate id
        await refused(hq, "PATCH", "/automation/rules/one", {"do": {"start": {"kind": "nope"}}}, "bad_rule", 422)
        await refused(hq, "POST", "/automation/rules/order", {"ids": ["one", "ghost"]}, "bad_rule", 422)
        assert len((await hq.http.get("/automation/rules")).json()) == 1  # nothing changed by any of them


async def test_the_old_policy_form_still_works_as_an_alias():
    async with running_hq(world(ships=2)) as hq:
        old = {"rules": [{"job": "station", "roles": ["COMMAND"], "params": {"waypoint": B}}], "reserved": ["SHIP-2"],
               "rescan_seconds": None}
        assert (await hq.http.put("/policy", json=old)).status_code == 200
        [rule] = (await hq.http.get("/automation/rules")).json()
        assert rule["id"] == "r1" and rule["match"]["roles"] == ["COMMAND"] and rule["do"]["start"]["kind"] == "station"
        assert (await hq.http.get("/policy")).json()["reserved"] == ["SHIP-2"]
        await refused(hq, "PUT", "/policy", {"rules": [{"job": "no_such_job"}]}, "bad_policy", 422)


def test_a_stored_old_policy_migrates_and_compares_equal_to_itself():
    old = {"enabled": True, "rescan_seconds": 600, "reserved": ["S"],
           "rules": [{"job": "scout", "frames": ["FRAME_PROBE"], "params": {}},
                     {"job": "stay", "ships": ["S1"], "params": {"waypoint": "W"}}]}
    policy = DispatcherPolicy.model_validate(old)
    assert [r.id for r in policy.rules] == ["r1", "r2"] and policy.rules[1].match.ships == ["S1"]
    assert (policy.rules[0].job, policy.rules[0].frames) == ("scout", ["FRAME_PROBE"])
    assert DispatcherPolicy.model_validate(policy.model_dump(mode="json")) == policy
