"""HQ operation routes on an extraction: members by role and site, and the sites sub-resource."""
import support.multi_ship  # noqa: F401  (registers the test_pool_hold actor)
from support.allocation import start_pool
from support.dispatcher import wait_for
from support.extraction import AST, FAR, seed, world
from support.hq import running_hq, start_operation

CREW = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}], "transport": ["T1"]}


async def start(hq) -> str:
    seed(hq.cache)
    actor_id = await start_operation(hq, "extraction", CREW)
    await wait_for(lambda: hq.supervisor.get(actor_id).sizing, limit=100_000)
    return actor_id


async def test_members_by_role_and_site():
    async with running_hq(server=world()) as hq:
        op = await start(hq)
        members = {(m["ship"], m["role"]): m["site"] for m in (await hq.http.get(f"/operations/{op}/ships")).json()}
        assert members[("M1", "extractor")] == AST and ("T1", "transport") in members

        add = await hq.http.post(f"/operations/{op}/ships", json={"ships": ["ST2"], "role": "transport"})
        assert add.status_code == 200 and add.json()["ships"] == ["ST2"], add.text
        surveyor = {"ships": ["SV"], "role": "surveyor", "site": AST}
        assert (await hq.http.post(f"/operations/{op}/ships", json=surveyor)).status_code == 200
        assert (await hq.http.get(f"/operations/{op}/sites")).json()[0]["surveyor"] == "SV"

        move = await hq.http.post(f"/operations/{op}/ships/move", json={"ships": ["M1"], "site": FAR})
        assert move.status_code == 200 and move.json()["ships"] == ["M1"], move.text
        remove = await hq.http.post(f"/operations/{op}/ships/remove", json={"ships": ["ST2"], "role": "transport"})
        assert remove.status_code == 200 and remove.json()["ships"] == ["ST2"], remove.text
        assert hq.dispatcher.fleet_ship("ST2")["state"] in ("held", "working")
        assert (await hq.http.delete(f"/operations/{op}")).status_code == 200


async def test_sites_list_sale_switch_and_remove():
    async with running_hq(server=world()) as hq:
        op = await start(hq)
        [site] = (await hq.http.get(f"/operations/{op}/sites")).json()
        assert site["waypoint"] == AST and site["store"] == "ST1"

        response = await hq.http.patch(f"/operations/{op}/sites/{AST}", json={"sale": "best"})
        assert response.status_code == 422 and response.json()["code"] == "bad_params"  # a site with a store
        response = await hq.http.patch(f"/operations/{op}/sites/{AST}", json={"sale": "transport"})
        assert response.status_code == 200, response.text
        assert (await hq.http.get(f"/operations/{op}/sites")).json()[0]["sale"] == "transport"

        response = await hq.http.delete(f"/operations/{op}/sites/{AST}")
        assert response.status_code == 200, response.text
        assert (await hq.http.delete(f"/operations/{op}")).status_code == 200


async def test_site_errors():
    async with running_hq(server=world()) as hq:
        op = await start(hq)
        cases = [
            ("GET", "/operations/nope/sites", None, 404, "unknown_operation"),
            ("PATCH", f"/operations/{op}/sites/{AST}", {"sale": "never"}, 422, "bad_params"),
            ("PATCH", f"/operations/{op}/sites/{AST}", {"sale": "here", "drift": True}, 422, "bad_params"),
            ("PATCH", f"/operations/{op}/sites/X1-NOWHERE", {"sale": "here"}, 422, "bad_params"),
            ("POST", f"/operations/{op}/ships", {"ships": ["NOPE"], "role": "transport"}, 404, "unknown_ship"),
            ("POST", f"/operations/{op}/ships", {"ships": ["T1"], "role": "transport"}, 409, "ship_already_member"),
            ("POST", f"/operations/{op}/ships", {"ships": ["ST2"], "role": "store"}, 422, "bad_params"),  # no site
            ("POST", f"/operations/{op}/ships/remove", {"ships": ["ST2"]}, 409, "ship_not_member"),
            ("POST", f"/operations/{op}/ships/move", {"ships": ["T1"], "site": FAR}, 409, "ship_not_member"),
        ]
        for method, path, body, status, code in cases:
            response = await hq.http.request(method, path, json=body)
            data = response.json()
            assert (response.status_code, data["code"]) == (status, code), (path, body, response.text)
            assert {"ok", "error_kind", "error", "fix", "blocked_by"} <= data.keys()
        assert (await hq.http.delete(f"/operations/{op}")).status_code == 200


async def test_an_operation_without_sites_has_none():
    async with running_hq() as hq:
        op = await start_pool(hq.dispatcher, ["SHIP-1"])
        response = await hq.http.get(f"/operations/{op}/sites")
        assert response.status_code == 404 and response.json()["code"] == "no_sites"


async def test_keep_and_prefer_goods_are_set_live_and_shown():
    async with running_hq(server=world()) as hq:
        op = await start(hq)
        url = f"/operations/{op}/sites/{AST}"
        response = await hq.http.patch(url, json={"keep": ["IRON_ORE"], "prefer_goods": ["COPPER_ORE"]})
        assert response.status_code == 200, response.text
        [site] = (await hq.http.get(f"/operations/{op}/sites")).json()
        assert site["keep"] == ["IRON_ORE"] and site["prefer_goods"] == ["COPPER_ORE"] and "held" in site
        assert (await hq.http.patch(url, json={})).status_code == 422
        assert (await hq.http.delete(f"/operations/{op}")).status_code == 200


async def test_goods_modes_are_set_live_and_unavailable_ones_refused_with_the_available_as_fix():
    async with running_hq(server=world()) as hq:
        op = await start(hq)
        url = f"/operations/{op}/sites/{AST}"
        body = {"goods": {"ICE_WATER": "jettison", "COPPER_ORE": "keep"}, "backup": {"COPPER_ORE": "best"}}
        response = await hq.http.patch(url, json=body)
        assert response.status_code == 200, response.text
        [site] = (await hq.http.get(f"/operations/{op}/sites")).json()
        assert site["goods"] == body["goods"] and site["backup"] == body["backup"] and site["keep"] == ["COPPER_ORE"]
        assert site["jettison"] == ["ICE_WATER"] and {"transport", "keep", "jettison"} <= set(site["available"])

        refused = await hq.http.patch(url, json={"goods": {"IRON_ORE": "here"}})  # no market within reach of AST
        data = refused.json()
        assert refused.status_code == 422 and data["code"] == "mode_unavailable" and "here" not in site["available"]
        assert {f["body"]["goods"]["IRON_ORE"] for f in data["fix"]} >= {"transport", "keep", "jettison"}
        assert (await hq.http.patch(url, json={"backup": {"ICE_WATER": "best"}})).status_code == 422  # not kept
        assert (await hq.http.patch(url, json={"jettison": ["FUEL"]})).status_code == 422
        cleared = await hq.http.patch(url, json={"goods": {"ICE_WATER": None, "COPPER_ORE": "default"}})
        assert cleared.status_code == 200 and (await hq.http.get(f"/operations/{op}/sites")).json()[0]["goods"] == {}
        assert (await hq.http.delete(f"/operations/{op}")).status_code == 200
