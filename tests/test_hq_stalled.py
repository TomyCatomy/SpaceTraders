"""GET /actors/stalled and the stalled counts in GET /health."""
from support.hq import running_hq
from support.stalled import LoopState, until_parked

from actors.stay import StayState


async def test_stalled_actor_and_idle_ships_show_up():
    async with running_hq() as hq:
        loop = LoopState(ship="SHIP-1")
        response = await hq.http.post("/actors", json=loop.model_dump(mode="json"))
        assert response.status_code == 201
        assert (await hq.http.post("/fleet/ships/hold", json={"ships": ["SHIP-2"]})).status_code == 200
        await until_parked(hq.supervisor, [loop.actor_id])
        hq.server.clock.advance(60)
        view = (await hq.http.get("/actors/stalled")).json()
        assert view["minutes"] == 20
        assert [(a["actor_id"], a["ships"]) for a in view["actors"]] == [(loop.actor_id, ["SHIP-1"])]
        assert "waiting for a price" in view["actors"][0]["reason"]
        assert view["actors"][0]["phase"].startswith("test_stall_loop:")
        ships = {s["ship"]: s for s in view["ships"]}
        assert set(ships) == {"SHIP-2"} and ships["SHIP-2"]["held"]
        assert "held from automation" in ships["SHIP-2"]["reason"]
        assert ships["SHIP-2"]["location"]["waypoint"]
        health = (await hq.http.get("/health")).json()
        assert health["stalled"] == {"minutes": 20, "actors": 1, "ships": 1, "parked": 0}


async def test_nothing_is_stalled_below_the_threshold():
    async with running_hq() as hq:
        view = (await hq.http.get("/actors/stalled", params={"minutes": 5})).json()
        assert view == {"minutes": 5, "actors": [], "parked": [], "ships": []}
        hq.server.clock.advance(6 * 60)
        ships = (await hq.http.get("/actors/stalled", params={"minutes": 5})).json()["ships"]
        assert {s["ship"] for s in ships} == {"SHIP-1", "SHIP-2"}
        assert all(not s["held"] and "no job" in s["reason"] for s in ships)
        assert (await hq.http.get("/actors/stalled", params={"minutes": 0})).status_code == 422


async def test_stalled_does_not_shadow_actor_routes():
    async with running_hq() as hq:
        assert (await hq.http.get("/actors/nope")).status_code == 404


async def test_a_parked_stay_is_listed_under_parked_and_its_ship_is_not_idle():
    async with running_hq() as hq:
        stay = StayState(ship="SHIP-1", at="X1-TEST-B2")
        assert (await hq.http.post("/actors", json=stay.model_dump(mode="json"))).status_code == 201
        await until_parked(hq.supervisor, [stay.actor_id])
        hq.server.clock.advance(5 * 3600)
        view = (await hq.http.get("/actors/stalled")).json()
        assert view["actors"] == [] and "SHIP-1" not in {s["ship"] for s in view["ships"]}
        assert [(a["actor_id"], a["ships"]) for a in view["parked"]] == [(stay.actor_id, ["SHIP-1"])]
        assert (await hq.http.get("/health")).json()["stalled"]["parked"] == 1
