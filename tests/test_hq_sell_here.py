"""HQ and sell-here extraction sites: start one, add and move drones to it, the refusal, and the site ranking."""
from support.dispatcher import wait_for
from support.extraction import GAS, SIPHON, SYSTEM, seed
from support.hq import running_hq
from support.sell_here import GAS2, GM, sell_here_world

PARAMS = {"sites": [{"extractors": ["D1"], "mode": "SIPHON", "waypoint": GAS, "sale": "here"},
                    {"extractors": ["D2"], "mode": "SIPHON", "waypoint": GAS2, "want_store": False}],
          "transports": ["T1"]}


async def test_start_add_and_move_drones_to_a_sell_here_site():
    server = sell_here_world()
    server.add_ship("D3", GAS, status="IN_ORBIT", mounts=[SIPHON], cargo_capacity=8, fuel=100, fuel_capacity=100,
                    speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    async with running_hq(server=server) as hq:
        seed(hq.cache, hq.server)
        sites = (await hq.http.get(f"/systems/{SYSTEM}/extraction-sites", params={"mode": "SIPHON"})).json()
        assert {s["waypoint"]: s["market_here"] for s in sites} == {GAS: GM, GAS2: None}
        response = await hq.http.post("/ships/D1/assign", json={"job": "extraction", "params": PARAMS})
        assert response.status_code == 201, response.text
        actor_id = response.json()["actor_id"]
        await wait_for(lambda: hq.supervisor.get(actor_id).sizing, limit=100_000)
        view = (await hq.http.get(f"/extractions/{actor_id}")).json()
        assert view["sites"][0]["sale"] == "here" and view["sites"][0]["sell_at"] == [GM]
        assert view["transports_needed"]["sites"][GAS]["needed"] == 0

        refused = await hq.http.post(f"/extractions/{actor_id}/ships",
                                     json={"role": "store", "ships": ["ST2"], "site": GAS})
        assert refused.status_code == 422 and "no store" in refused.text
        move = await hq.http.post(f"/extractions/{actor_id}/ships/move",
                                  json={"ships": ["D2"], "waypoint": GAS, "mode": "SIPHON", "sale": "here"})
        assert move.status_code == 200, move.text
        add = await hq.http.post(f"/extractions/{actor_id}/ships", json={"role": "extractor", "ships": ["D3"],
                                                                         "site": GAS})
        assert add.status_code == 200, add.text
        view = (await hq.http.get(f"/extractions/{actor_id}")).json()
        here = [e["ship"] for e in view["sites"][0]["extractors"]]
        assert here[:2] == ["D1", "D3"] and (view["leaving"].get("D2") == GAS or "D2" in here)  # after its cycle
        switch = await hq.http.post(f"/extractions/{actor_id}/sites/{GAS}", json={"sale": "auto"})
        assert switch.status_code == 200, switch.text
        assert (await hq.http.get(f"/extractions/{actor_id}")).json()["sites"][0]["sale"] == "auto"
        bad = await hq.http.post(f"/extractions/{actor_id}/sites/{GAS}", json={"sale": "sometimes"})
        unknown = await hq.http.post(f"/extractions/{actor_id}/sites/NOWHERE", json={"sale": "here"})
        assert bad.status_code == 422 and unknown.status_code == 422
        assert (await hq.http.post(f"/actors/{actor_id}/cancel")).status_code == 200


async def test_a_sell_here_site_without_a_market_nearby_is_refused():
    async with running_hq(server=sell_here_world()) as hq:
        seed(hq.cache, hq.server)
        params = {"sites": [{"extractor": "D2", "mode": "SIPHON", "waypoint": GAS2, "sale": "here"}]}
        response = await hq.http.post("/ships/D2/assign", json={"job": "extraction", "params": params})
        assert response.status_code == 422 and "no known market within 10" in response.text, response.text
