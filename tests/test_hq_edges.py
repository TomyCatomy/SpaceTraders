"""HQ rough edges: take + fix of a start, site fix of an add, ledger yields, ledger filters, price-history since,
market search and the previous outcome of a working ship."""
from datetime import timedelta

from support.allocation import start_pool
from support.dispatcher import A, wait_for
from support.extraction import AST, SYSTEM, seed, world
from support.hq import running_hq

import actors.stay  # noqa: F401  (registers the stay actor)
from hq.routes.fleet import _labelled

STAY = {"kind": "station", "ships": {"ship": ["SHIP-1"]}, "params": {"waypoint": A, "stay": True},
        "title": "Parked", "labels": ["t:1"]}
CREW = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}], "transport": ["T1"]}


def entry(key, ship, at, amount, kind="SELL", good="IRON_ORE", actor="op-1"):
    return {"key": key, "at": at, "ship": ship, "actor_id": actor, "actor_kind": "trade", "kind": kind,
            "amount": amount, "waypoint": None, "good": good, "units": 2}


async def test_a_pooled_ship_is_refused_with_a_take_request_and_taken_with_take():
    async with running_hq() as hq:
        pool = await start_pool(hq.dispatcher, ["SHIP-1"])
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working")
        refused = await hq.http.post("/operations", json=STAY)
        data = refused.json()
        assert refused.status_code == 409 and data["code"] == "ship_in_operation" and data["blocked_by"] == [pool]
        again = data["fix"][0]
        assert (again["method"], again["path"], again["body"]["take"]) == ("POST", "/operations", True)
        assert data["fix"][1]["path"] == f"/operations/{pool}/ships/remove"
        taken = await hq.http.request(again["method"], again["path"], json=again["body"])
        assert taken.status_code == 201, taken.text
        shown = taken.json()
        assert shown["title"] == "Parked" and shown["labels"] == ["t:1"] and shown["id"] != pool
        assert [m["ship"] for m in (await hq.http.get(f"/operations/{pool}/ships")).json()] == []
        assert any(o["title"] == "Parked" for o in (await hq.http.get("/operations")).json())


async def test_an_add_without_a_site_names_the_field_and_lists_the_sites():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        started = await hq.http.post("/operations", json={"kind": "extraction", "ships": CREW})
        op = started.json()["id"]
        await wait_for(lambda: hq.supervisor.get(op).sizing, limit=100_000)
        response = await hq.http.post(f"/operations/{op}/ships", json={"ships": ["ST2"], "role": "store"})
        data = response.json()
        assert response.status_code == 422 and "give `site`" in data["error"] and AST in data["error"]
        assert data["fix"][0]["body"] == {"ships": ["ST2"], "role": "store", "site": AST}


async def test_a_site_without_surveys_yields_what_its_ships_sold():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        op = (await hq.http.post("/operations", json={"kind": "extraction", "ships": CREW})).json()["id"]
        await wait_for(lambda: hq.supervisor.get(op).sizing, limit=100_000)
        site = (await hq.http.get(f"/operations/{op}/sites")).json()[0]
        assert site["yields"]["source"] == "unknown"
        now = hq.server.clock.now()
        hq.cache.note_ledger([entry("a", "M1", now, 100, good="ICE_WATER"), entry("b", "M1", now, 300,
                                                                                    good="IRON_ORE"),
                              entry("c", "OTHER", now, 50, good="GOLD")], now)
        yields = (await hq.http.get(f"/operations/{op}/sites")).json()[0]["yields"]
        assert yields == {"source": "ledger", "goods": {"ICE_WATER": 0.5, "IRON_ORE": 0.5}}


async def test_ledger_filters_and_the_cut_header():
    async with running_hq(server=world()) as hq:
        now = hq.server.clock.now()
        hq.cache.note_ledger([entry("a", "T1", now - timedelta(hours=3), 100), entry("b", "T2", now, -40, "PURCHASE"),
                              entry("c", "T1", now - timedelta(hours=1), 70, good="GOLD", actor="op-2")], now)
        one = await hq.http.get("/ledger", params={"operation_id": "op-1"})
        assert {e["ship"] for e in one.json()} == {"T1", "T2"} and one.headers["x-cut"] == "false"
        assert [e["good"] for e in (await hq.http.get("/ledger", params={"good": "GOLD"})).json()] == ["GOLD"]
        assert [e["ship"] for e in (await hq.http.get("/ledger", params={"kind": "PURCHASE"})).json()] == ["T2"]
        cut = await hq.http.get("/ledger", params={"ship": "T1", "limit": 1})
        assert len(cut.json()) == 1 and cut.headers["x-cut"] == "true"
        grouped = (await hq.http.get("/ledger", params={"group": "kind", "ship": "T1"})).json()
        assert grouped["total"]["net"] == 170 and [r["keys"]["kind"] for r in grouped["rows"]] == ["SELL"]
        assert (await hq.http.get("/ledger", params={"group": "ship"})).json()["total"]["net"] == 130


async def test_price_history_since_and_the_market_search_over_every_system():
    async with running_hq(server=world()) as hq:
        seed(hq.cache)
        later = (hq.server.clock.now() + timedelta(days=1)).isoformat()
        assert (await hq.http.get("/price-history", params={"since": later})).json() == []
        everywhere = (await hq.http.get("/markets", params={"good": "IRON_ORE"})).json()
        in_system = (await hq.http.get("/markets", params={"good": "IRON_ORE", "system": SYSTEM})).json()
        assert everywhere and everywhere == in_system
        assert (await hq.http.get("/markets", params={"good": "NOPE"})).json() == []


def test_a_working_ship_shows_its_last_job_as_previous_outcome():
    ship = {"symbol": "S", "state": "working", "last_outcome": "trade FAILED: boom"}
    assert _labelled(ship) == {**ship, "last_outcome": None, "previous_outcome": "trade FAILED: boom"}
    idle = {"symbol": "S", "state": "idle", "last_outcome": "trade DONE"}
    assert _labelled(idle) == idle
