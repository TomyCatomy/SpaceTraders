"""MCP tools: argument names, short errors, income reads, reach in prospects, overview dedupe, typed buy entries."""
import json
from datetime import timedelta

from support.dispatcher import wait_for
from support.extraction import AST, GAS, SYSTEM, seed, world
from support.hq import running_hq
from support.mcp import agent_for

from actors.fetch import FetchShipState
from mcp_server import views
from models.fleet.ship import Ship
from runtime.clock import FakeClock

CREW = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}], "transport": ["T1"]}


async def test_a_wrong_argument_name_is_one_short_line():
    async with running_hq() as hq, agent_for(hq) as agent:
        bad = await agent.refused("ship", symbol="SHIP-1")
        assert bad["code"] == "bad_arguments" and "unknown argument symbol" in bad["error"]
        assert "ship: missing" in bad["error"] and "Takes: ship" in bad["error"]
        assert "validation error" not in json.dumps(bad) and len(json.dumps(bad)) < 250
        text = (await agent.raw("operation", id="x")).content[0].text
        assert "unknown argument id" in text and "operation_id: missing" in text
        wrong_type = await agent.refused("ships", limit="many")
        assert wrong_type["code"] == "bad_arguments" and "limit" in wrong_type["error"]


async def test_the_conventions_ship_operation_id_rule_id():
    async with running_hq() as hq, agent_for(hq) as agent:
        assert (await agent.call("ship", ship="SHIP-1"))["symbol"] == "SHIP-1"
        assert await agent.call("ships", operation_id="none") == []
        for tool in ("operation", "pause_operation", "stop_operation", "operation_ships"):
            assert (await agent.refused(tool, operation_id="nope"))["code"] == "unknown_operation"
        assert (await agent.refused("delete_rule", rule_id="nope"))["code"] == "unknown_rule"


async def test_start_operation_buy_entries_are_typed_with_short_errors():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        tools = {t.name: t for t in (await agent.client.list_tools()).tools}
        schema = json.dumps(tools["start_operation"].input_schema)
        assert "credit_reserve" in schema and "max_price" in schema and "INSIDE" in tools["start_operation"].description
        beside = await agent.refused("start_operation", kind="extraction",
                                     ships={"extractor": [{"buy": {"count": 1}, "site": AST}]})
        assert beside["code"] == "bad_arguments" and len(beside["error"]) < 400
        assert 'ships={"extractor"' in beside["error"]  # the error gives an example of the shape
        assert "ships.extractor.0.buy.type: missing" in beside["error"] and "site" in beside["error"]
        flat = await agent.refused("start_operation", kind="extraction", ships={"extractor": [{"buy": "SHIP_X"}]})
        assert flat["code"] == "bad_arguments" and len(flat["error"]) < 300
        junk = await agent.refused("start_operation", kind="extraction", ships={"extractor": [5]})
        assert junk["code"] == "bad_arguments" and len(junk["error"]) < 300


async def test_buy_entries_reach_hq_as_a_buy_body_and_slots_as_ships():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        buy = {"buy": {"type": "SHIP_MINING_DRONE", "site": AST, "mode": "MINE", "max_price": 1, "credit_reserve": 5}}
        refused = await agent.refused("start_operation", kind="extraction", ships={"extractor": [buy]})
        assert refused["code"] != "bad_arguments"  # HQ's own answer (nothing known to buy), not a schema error
        started = await agent.call("start_operation", kind="extraction", ships=CREW)
        await wait_for(lambda: hq.supervisor.get(started["id"]).sizing, limit=100_000)
        one = await agent.call("operation", operation_id=started["id"])
        assert one["params"]["sites"][0]["waypoint"] == AST and one["params"]["sites"][0]["drift"] is False


async def test_ship_shows_mounts_to_tell_mining_from_siphon():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        mounts = {s: (await agent.call("ship", ship=s)).get("mounts") for s in ("M1", "D1")}
        assert mounts["M1"] == ["MOUNT_MINING_LASER_I"] and mounts["D1"] == ["MOUNT_GAS_SIPHON_I"]


async def test_income_reads():
    async with running_hq(server=world(), with_scheduler=True) as hq, agent_for(hq) as agent:
        now = hq.server.clock.now()
        entries = [("A", "T1", now - timedelta(hours=2), 1_000, "SELL"), ("B", "T1", now - timedelta(hours=1), -400,
                                                                        "PURCHASE")]
        hq.cache.note_ledger([{"key": k, "at": at, "ship": ship, "actor_id": None, "actor_kind": "trade",
                               "kind": kind, "amount": amount, "waypoint": None, "good": "IRON_ORE", "units": 1}
                              for k, ship, at, amount, kind in entries], now)
        assert (await agent.call("earnings"))["total"]["net"] == 600
        assert (await agent.call("earnings", hours=3, detail=True))["by_ship"][0]["key"] == "T1"
        rates = await agent.call("earnings_rates")
        assert rates[0]["ship"] == "T1" and rates[0]["net"] == 600
        grouped = await agent.call("ledger", group=["kind"])
        assert {r["keys"]["kind"] for r in grouped["rows"]} == {"SELL", "PURCHASE"} and grouped["total"]["net"] == 600
        since = (now - timedelta(minutes=90)).isoformat()
        assert (await agent.call("ledger", group=["ship"], since=since))["total"]["net"] == -400
        newest = await agent.call("ledger", limit=1)
        assert [e["kind"] for e in newest["entries"]] == ["PURCHASE"] and "cut" in newest  # the newest, one cut
        assert (await agent.refused("ledger", group=["nope"]))["code"] == "bad_params"
        assert isinstance(await agent.call("price_history", good="IRON_ORE", hours=1, limit=5), dict)
        usage = await agent.call("api_usage", minutes=5)
        assert usage["limit_per_minute"] > 0 and "requests" in usage


async def test_extraction_sites_and_prospect_reach():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        hq.cache.store(await _fetch_ship(hq, "M1"))
        sites = await agent.call("extraction_sites", system=SYSTEM, ships=["M1"], drift=["M1"])
        row = next(s for s in sites if s["waypoint"] == AST)
        assert row["access"][0]["ship"] == "M1" and row["access"][0]["how"] and "values" not in row
        siphon = await agent.call("extraction_sites", system=SYSTEM, mode="SIPHON")
        assert [s["waypoint"] for s in siphon] == [GAS]
        found = await agent.call("prospects", kind="extraction", ship="M1", drift=True)
        reach = {s["waypoint"]: s.get("reach") for s in found["sites"]}
        assert reach[AST]["ship"] == "M1" and reach[AST]["how"]
        assert (await agent.refused("prospects", kind="extraction", ship="NOPE"))["code"] == "unknown_ship"


async def _fetch_ship(hq, symbol: str) -> FetchShipState:
    result = Ship.model_validate(hq.server._ship_json(hq.server.ships[symbol]))
    return FetchShipState(ship=symbol, result=result, fetched_at=FakeClock().now())


def test_overview_attention_is_deduplicated_and_fix_bodies_trimmed():
    item = {"code": "stalled_operation", "subject": {"kind": "operation", "id": "op-1"}, "message": "no progress",
            "fix": [{"label": "stop it", "method": "DELETE", "path": "/operations/op-1", "body": None},
                    {"label": "big", "method": "POST", "path": "/x", "body": {"k": "v" * 300}}]}
    other = {**item, "subject": {"kind": "operation", "id": "op-2"}}
    out = views.attention([item, item, item, other])
    assert [(i["subject"]["id"], i.get("count")) for i in out] == [("op-1", 3), ("op-2", None)]
    assert out[0]["fix"][0]["path"] == "/operations/op-1" and out[0]["fix"][1]["body"].startswith("(+")
    assert views.attention([]) == []


async def test_market_tools_and_price_history_newest_first_without_repeats():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        listed = await agent.call("markets", system=SYSTEM, good="IRON_ORE", role="import")
        assert len(listed) == 2
        assert all(m["goods"][0]["good"] == "IRON_ORE" for m in listed)
        one = await agent.call("market", waypoint=listed[0]["market"])
        assert "IRON_ORE" in one["imports"] and one["prices_at"] and one["goods"][0]["buy"] > 0
        assert [g["good"] for g in (await agent.call("market", waypoint=one["market"], good="IRON_ORE"))["goods"]] \
            == ["IRON_ORE"]
        assert (await agent.refused("market", waypoint="X1-NOPE-A1"))["code"] == "not_cached"
        assert await agent.call("markets", system=SYSTEM, good="IRON_ORE") == []


def test_price_history_shape_drops_repeats_and_puts_the_newest_first():
    from mcp_server.tools.income import _newest

    def point(at, price, supply="MODERATE", market="M"):
        return {"market": market, "good": "G", "at": at, "purchase_price": price, "sell_price": price - 1,
                "supply": supply}
    points = [point("t1", 10), point("t2", 10), point("t3", 12), point("t4", 12, "HIGH"), point("t5", 10),
              point("t1", 10, market="N")]
    out = _newest(3)(points)
    assert [p["at"] for p in out["points"]] == ["t1", "t5", "t4"] and out["latest_at"] == "t1" and out["older"] == 2
    assert _newest(0)([]) == {"latest_at": None, "points": [], "collapsed": None}
    assert out["collapsed"] == 1 and [p.get("collapsed") for p in out["points"]] == [None, None, None]


async def test_operation_sites_show_what_a_site_yields():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        crew = {"extractor": [{"ship": "M1", "site": AST}]}
        started = await agent.call("start_operation", kind="extraction", ships=crew)
        sites = await agent.call("operation_sites", operation_id=started["id"])
        assert sites[0]["yields"] == {"source": "unknown"}  # no valid survey cached: dropped empty goods
