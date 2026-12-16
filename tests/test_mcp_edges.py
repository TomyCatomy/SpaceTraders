"""MCP rough edges: short confirmations, one-level JSON, labels and take, ledger filters, markets and construction."""
import json
from datetime import timedelta

from support.allocation import start_pool
from support.dispatcher import A, wait_for
from support.extraction import AST, seed, world
from support.gate import GATE, gate_world
from support.hq import running_hq
from support.mcp import agent_for

import actors.stay  # noqa: F401  (registers the stay actor)
from actors.fetch import FetchConstructionState
from harness.crash import make_api

CREW = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}], "transport": ["T1"]}


async def _extraction(hq, agent) -> str:
    seed(hq.cache)
    op = (await agent.call("start_operation", kind="extraction", ships=CREW))["id"]
    await wait_for(lambda: hq.supervisor.get(op).sizing, limit=100_000)
    return op


async def test_tools_answer_one_json_text_without_a_structured_wrapper():
    async with running_hq() as hq, agent_for(hq) as agent:
        result = await agent.raw("ships")
        assert result.structured_content is None and isinstance(json.loads(result.content[0].text), list)
        assert all(t.output_schema is None for t in (await agent.client.list_tools()).tools)


async def test_write_tools_confirm_briefly_and_give_the_full_answer_with_detail():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        op = await _extraction(hq, agent)
        short = await agent.call("set_site_sale", operation_id=op, waypoint=AST, sale="transport")
        assert short["ok"] is True and short["operation_id"] == op
        assert short["changed"] == {"waypoint": AST, "sale": "transport"} and "state" not in short
        goods = await agent.call("set_site_sale", operation_id=op, waypoint=AST, goods={"ICE_WATER": "jettison"},
                                 keep=["COPPER_ORE"])
        assert goods["changed"]["goods"] == {"ICE_WATER": "jettison"} and goods["ok"] is True
        refused = await agent.refused("set_site_sale", operation_id=op, waypoint=AST, goods={"IRON_ORE": "here"})
        assert refused["code"] == "mode_unavailable" and refused["fix"]
        full = await agent.call("set_site_sale", operation_id=op, waypoint=AST, sale="transport", detail=True)
        assert "state" in full and len(json.dumps(full)) > len(json.dumps(short))
        added = await agent.call("add_ships", operation_id=op, ships=["ST2"], role="transport")
        assert added["ships"] == ["ST2"] and added["changed"]["role"] == "transport" and len(json.dumps(added)) < 400
        assert (await agent.call("pause_operation", operation_id=op))["operation_id"] == op
        assert "state" not in await agent.call("resume_operation", operation_id=op)


async def test_add_ships_without_a_site_says_which_field_and_lists_the_sites():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        op = await _extraction(hq, agent)
        bad = await agent.refused("add_ships", operation_id=op, ships=["ST2"], role="store")
        assert "give `site`" in bad["error"] and AST in bad["error"] and bad["fix"][0]["body"]["site"] == AST


async def test_start_operation_title_labels_take_and_patched_labels():
    async with running_hq() as hq, agent_for(hq) as agent:
        pool = await start_pool(hq.dispatcher, ["SHIP-1"])
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working")
        stay = {"kind": "station", "ships": {"ship": ["SHIP-1"]}, "params": {"waypoint": A, "stay": True}}
        bad = await agent.refused("start_operation", **stay)
        assert bad["code"] == "ship_in_operation" and bad["blocked_by"] == [pool]
        assert bad["fix"][0]["body"]["take"] is True
        started = await agent.call("start_operation", **stay, take=True, title="Parked", labels=["x"])
        assert started["title"] == "Parked" and started["labels"] == ["x"]
        patched = await agent.call("patch_operation", operation_id=started["id"], labels=["y", "z"], title="Still")
        assert patched["labels"] == ["y", "z"] and patched["title"] == "Still"
        listed = await agent.call("operations")
        assert any(o["title"] == "Still" and o["labels"] == ["y", "z"] for o in listed)


async def test_ledger_filters_say_when_rows_were_cut():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        now = hq.server.clock.now()
        rows = [{"key": f"k{i}", "at": now - timedelta(minutes=i), "ship": "T1" if i % 2 else "T2", "actor_id": "op-1",
                 "actor_kind": "trade", "kind": "SELL" if i < 4 else "PURCHASE", "amount": 10, "waypoint": None,
                 "good": "ORE", "units": 1} for i in range(6)]
        hq.cache.note_ledger(rows, now)
        cut = await agent.call("ledger", ship="T1", limit=2)
        assert len(cut["entries"]) == 2 and "cut" in cut
        whole = await agent.call("ledger", operation_id="op-1", kind="PURCHASE", good="ORE")
        assert len(whole["entries"]) == 2 and "cut" not in whole
        assert (await agent.call("ledger", group=["kind"], ship="T1"))["total"]["count"] == 3


async def test_markets_without_a_system_and_price_history_since():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        everywhere = await agent.call("markets", good="IRON_ORE", role="import")
        assert len(everywhere) == 2 and everywhere == await agent.call("markets", good="IRON_ORE", role="import",
                                                                       system="X1-TEST")
        later = (hq.server.clock.now() + timedelta(days=1)).isoformat()
        assert (await agent.call("price_history", good="IRON_ORE", since=later)).get("points", []) == []


async def test_construction_tool_shows_materials_required_and_fulfilled():
    async with running_hq(server=gate_world()) as hq, agent_for(hq) as agent:
        assert (await agent.refused("construction", waypoint=GATE))["code"] == "not_cached"
        site = await make_api(hq.server.transport()).systems.get_construction("X1-TEST", GATE)
        hq.cache.store(FetchConstructionState(system="X1-TEST", waypoint=GATE, result=site,
                                              fetched_at=hq.server.clock.now()))
        got = await agent.call("construction", waypoint=GATE)
        assert got["materials"][0] == {"good": "FAB_MATS", "required": 60, "fulfilled": 20, "remaining": 40}
