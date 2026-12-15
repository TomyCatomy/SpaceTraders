"""Dry runs of the rules (`POST /automation/rules/preview`, `POST /automation/rules/{id}/preview`): per idle ship what
would happen, and nothing does."""
from support.dispatcher import B, world
from support.hq import running_hq

import actors.stay  # noqa: F401  (registers the stay job)

STAY = {"kind": "station", "params": {"waypoint": B, "stay": True}}


async def test_a_stored_rule_previews_the_ships_it_would_act_on_and_starts_nothing():
    async with running_hq(world(ships=3)) as hq:
        await hq.http.patch("/automation", json={"enabled": False})  # nothing runs by itself
        await hq.http.post("/automation/rules", json={"id": "hold4", "match": {"ships": ["SHIP-3"]},
                                                      "do": {"hold": True}})
        await hq.http.post("/automation/rules", json={"id": "park", "match": {"ships": ["SHIP-1", "SHIP-2"]},
                                                      "do": {"start": STAY}})
        preview = (await hq.http.post("/automation/rules/park/preview")).json()
        assert [(s["ship"], s["would"], s["job"]) for s in preview["ships"]] == [
            ("SHIP-1", "start", "station"), ("SHIP-2", "start", "station")]
        held = (await hq.http.post("/automation/rules/hold4/preview")).json()
        assert [(s["ship"], s["would"], s["rule"]) for s in held["ships"]] == [("SHIP-3", "hold", "hold4")]
        assert hq.dispatcher.operations() == []  # a preview starts nothing
        assert {s["state"] for s in (await hq.http.get("/fleet/ships")).json()} <= {"idle", "held"}


async def test_a_draft_is_tried_at_a_position_among_the_stored_rules():
    async with running_hq(world(ships=2)) as hq:
        await hq.http.patch("/automation", json={"enabled": False})
        await hq.http.post("/automation/rules", json={"id": "all", "do": {"start": STAY}})
        draft = {"id": "first", "match": {"ships": ["SHIP-2"]}, "do": {"hold": True}}
        last = (await hq.http.post("/automation/rules/preview", json={"rule": draft})).json()
        assert last["ships"] == []  # at the end the stored rule wins SHIP-2
        first = (await hq.http.post("/automation/rules/preview", json={"rule": draft, "position": 0})).json()
        assert [(s["ship"], s["would"]) for s in first["ships"]] == [("SHIP-2", "hold")]
        assert (await hq.http.get("/automation/rules")).json()[0]["id"] == "all"  # not stored
        bad = await hq.http.post("/automation/rules/preview", json={"rule": {"do": {}}})
        assert bad.status_code == 422 and bad.json()["code"] == "bad_params"


async def test_without_a_body_every_idle_ship_is_listed_with_what_the_rules_would_do():
    async with running_hq(world(ships=3)) as hq:
        await hq.http.patch("/automation", json={"enabled": False})
        await hq.http.post("/automation/rules", json={"id": "j", "match": {"ships": ["SHIP-1"]},
                                                      "do": {"join": {"kind": "trade"}}})  # nothing to join
        await hq.http.post("/automation/rules", json={"id": "h", "match": {"ships": ["SHIP-2"]}, "do": {"hold": True}})
        found = (await hq.http.post("/automation/rules/preview")).json()
        assert found["enabled"] is False and found["targets"] == []
        assert {s["ship"]: s["would"] for s in found["ships"]} == {"SHIP-1": "decline", "SHIP-2": "hold",
                                                                  "SHIP-3": "no_match"}
