"""HQ and sell-here extraction sites: start one, add and move drones to it, the refusal, and the site ranking."""
from support.dispatcher import wait_for
from support.extraction import GAS, SIPHON, SYSTEM, seed
from support.hq import running_hq, start_operation
from support.sell_here import GAS2, GM, sell_here_world

PARAMS = {"sites": [{"mode": "SIPHON", "waypoint": GAS, "sale": "here"},
                    {"mode": "SIPHON", "waypoint": GAS2, "want_store": False}], "transports": ["T1"]}
CREW = {"extractor": [{"ship": "D1", "site": GAS, "mode": "SIPHON"}, {"ship": "D2", "site": GAS2, "mode": "SIPHON"}]}


async def test_start_add_and_move_drones_to_a_sell_here_site():
    server = sell_here_world()
    server.add_ship("D3", GAS, status="IN_ORBIT", mounts=[SIPHON], cargo_capacity=8, fuel=100, fuel_capacity=100,
                    speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    async with running_hq(server=server) as hq:
        seed(hq.cache, hq.server)
        sites = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites", params={"mode": "SIPHON"})).json()
        assert {s["waypoint"]: s["market_here"] for s in sites} == {GAS: GM, GAS2: None}
        actor_id = await start_operation(hq, "extraction", CREW, PARAMS)
        await wait_for(lambda: hq.supervisor.get(actor_id).sizing, limit=100_000)
        sites = (await hq.http.get(f"/operations/{actor_id}/sites")).json()
        assert sites[0]["sale"] == "here" and sites[0]["sell_at"] == [GM]
        assert hq.supervisor.get(actor_id).sizing["sites"][GAS]["needed"] == 0

        refused = await hq.http.post(f"/operations/{actor_id}/ships",
                                     json={"role": "store", "ships": ["ST2"], "site": GAS})
        assert refused.status_code == 422 and "no store" in refused.text
        fix = refused.json()["fix"]  # sell by transport first, then add the store
        assert [(f["method"], f["path"]) for f in fix] == [("PATCH", f"/operations/{actor_id}/sites/{GAS}"),
                                                           ("POST", f"/operations/{actor_id}/ships")]
        assert fix[0]["body"] == {"sale": "transport"} and fix[1]["body"]["role"] == "store"
        move = await hq.http.post(f"/operations/{actor_id}/ships/move",
                                  json={"ships": ["D2"], "site": GAS, "mode": "SIPHON", "sale": "here"})
        assert move.status_code == 200, move.text
        add = await hq.http.post(f"/operations/{actor_id}/ships", json={"role": "extractor", "ships": ["D3"],
                                                                        "site": GAS})
        assert add.status_code == 200, add.text
        sites = (await hq.http.get(f"/operations/{actor_id}/sites")).json()
        here = [e["ship"] for e in sites[0]["extractors"]]
        leaving = hq.supervisor.get(actor_id).leaving
        # D2 comes after its cycle: still leaving GAS2, or already here (before or after D3, depending on timing)
        assert {"D1", "D3"} <= set(here) and (leaving.get("D2") == GAS or "D2" in here)
        switch = await hq.http.patch(f"/operations/{actor_id}/sites/{GAS}", json={"sale": "auto"})
        assert switch.status_code == 200, switch.text
        assert (await hq.http.get(f"/operations/{actor_id}/sites")).json()[0]["sale"] == "auto"
        bad = await hq.http.patch(f"/operations/{actor_id}/sites/{GAS}", json={"sale": "sometimes"})
        unknown = await hq.http.patch(f"/operations/{actor_id}/sites/NOWHERE", json={"sale": "here"})
        assert bad.status_code == 422 and unknown.status_code == 422
        assert (await hq.http.delete(f"/operations/{actor_id}")).status_code == 200


async def test_a_sell_here_site_without_a_market_nearby_is_refused():
    async with running_hq(server=sell_here_world()) as hq:
        seed(hq.cache, hq.server)
        params = {"sites": [{"mode": "SIPHON", "waypoint": GAS2, "sale": "here"}]}
        body = {"kind": "extraction", "ships": {"extractor": [{"ship": "D2", "site": GAS2}]}, "params": params}
        response = await hq.http.post("/operations", json=body)
        assert response.status_code == 422 and "no known market within 10" in response.text, response.text
