"""HQ's construction view: a site's progress from the cache, while BuildGate (started over HQ) supplies it."""
from support.gate import GATE, gate_world
from support.hq import running_hq

from actors.fetch import FetchConstructionState
from harness.crash import make_api

URL = f"/systems/X1-TEST/waypoints/{GATE}/construction"


async def test_construction_progress_from_the_cache_and_a_gate_started_over_hq():
    async with running_hq(server=gate_world()) as hq:
        assert (await hq.http.get(URL)).status_code == 404  # never seen
        site = await make_api(hq.server.transport()).systems.get_construction("X1-TEST", GATE)
        hq.cache.store(FetchConstructionState(system="X1-TEST", waypoint=GATE, result=site,
                                              fetched_at=hq.server.clock.now()))
        body = (await hq.http.get(URL)).json()
        assert body["is_complete"] is False and body["materials"][0] == {
            "good": "FAB_MATS", "required": 60, "fulfilled": 20, "remaining": 40}
        assert (await hq.http.get(f"/systems/X1-OTHER/waypoints/{GATE}/construction")).status_code == 404

        started = await hq.http.post("/actors", json={
            "kind": "build_gate", "ship": "SHIP-1", "system": "X1-TEST", "credit_reserve": 10_000, "borrow": 0,
            "max_unit_price": {"FAB_MATS": 200, "ADVANCED_CIRCUITRY": 800}})
        assert started.status_code == 201, started.text
        await hq.settle()
        body = (await hq.http.get(URL)).json()
        assert body["is_complete"] is True and {m["good"]: m["remaining"] for m in body["materials"]} == {
            "FAB_MATS": 0, "ADVANCED_CIRCUITRY": 0}
        actor = (await hq.http.get(f"/actors/{started.json()['actor_id']}")).json()
        assert actor["status"] == "DONE", actor
