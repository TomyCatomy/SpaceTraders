"""The MCP tools, one test per group, against an HQ app over the FakeServer."""
from support.dispatcher import A
from support.hq import park, running_hq
from support.mcp import agent_for

EXPECTED_TOOLS = {
    "overview", "budget", "stalled", "ships", "ship", "hold_ships", "release_ships", "buy_ships", "ship_orders",
    "operations", "operation", "operation_kinds", "start_operation", "stop_operation", "pause_operation",
    "resume_operation", "patch_operation", "operation_ships", "add_ships", "remove_ships", "move_ships",
    "operation_sites", "set_site_sale", "remove_site", "automation", "set_automation", "rules", "add_rule",
    "update_rule", "delete_rule", "order_rules", "preview_rules", "prospects", "extraction_sites", "earnings",
    "earnings_rates", "ledger", "trades", "outcomes", "price_history", "api_usage", "trading_settings",
    "set_trading_settings",
                  "market", "markets", "construction", "supply_chain", "budgets", "set_budget", "delete_budget",
                  "drop_cash", "cancel_funding"}


async def test_the_tool_set_and_descriptions():
    async with running_hq() as hq, agent_for(hq) as agent:
        tools = (await agent.client.list_tools()).tools
        assert {t.name for t in tools} == EXPECTED_TOOLS
        assert all(t.description and len(t.description) < 450 for t in tools)
        assert {t.name for t in tools if t.annotations.read_only_hint} >= {"overview", "ships", "operations"}


async def test_status_tools():
    async with running_hq() as hq, agent_for(hq) as agent:
        overview = await agent.call("overview")
        assert overview["ships_by_state"]["idle"] == 2 and "attention" not in overview  # empty: dropped
        assert await agent.call("stalled") is not None
        refused = await agent.refused("budget")  # no budget wired into this app
        assert refused["code"] == "budget_unavailable"
    async with running_hq(with_budget=True) as hq, agent_for(hq) as agent:
        assert (await agent.call("budget"))["reserved"] == 0


async def test_fleet_tools_list_one_hold_release():
    async with running_hq() as hq, agent_for(hq) as agent:
        rows = await agent.call("ships")
        assert [r["symbol"] for r in rows] == ["SHIP-1", "SHIP-2"]
        assert rows[0]["state"] == "idle" and rows[0]["at"] == A and rows[0]["fuel"] == "400/400"
        assert "actions" not in rows[0] and "registration_role" not in rows[0]
        full = await agent.call("ships", detail=True)
        assert "actions" in full[0]
        assert (await agent.call("ship", ship="SHIP-1"))["actions"]
        await agent.call("hold_ships", ships=["SHIP-1"])
        assert [r["symbol"] for r in await agent.call("ships", state="held")] == ["SHIP-1"]
        await agent.call("release_ships", ships=["SHIP-1"])
        assert await agent.call("ships", state="held") == []
        assert (await agent.refused("ship", ship="NOPE"))["code"] == "unknown_ship"


async def test_operation_tools_start_get_pause_resume_patch_stop():
    async with running_hq() as hq, agent_for(hq) as agent:
        kinds = await agent.call("operation_kinds")
        station = next(k for k in kinds if k["kind"] == "station")
        assert "params_schema" not in station and "roles" in station
        schema = await agent.call("operation_kinds", kind="station")
        assert "params_schema" in schema
        started = await agent.call("start_operation", kind="station", ships={"ship": ["SHIP-1"]},
                                   params={"waypoint": A, "stay": True})
        op = started["id"]
        listed = await agent.call("operations")
        assert [(o["id"], o["kind"]) for o in listed] == [(op, "station")] and listed[0]["ships"] == ["SHIP-1:ship"]
        assert [o["ship"] for o in await agent.call("operation_ships", operation_id=op)] == ["SHIP-1"]
        one = await agent.call("operation", operation_id=op)
        assert one["id"] == op and one["params"]
        assert (await agent.call("pause_operation", operation_id=op))["ok"]
        assert (await agent.call("operation", operation_id=op))["status"] == "paused"
        await agent.call("resume_operation", operation_id=op)
        patched = await agent.call("patch_operation", operation_id=op, title="parked", labels=["x"])
        assert patched["title"] == "parked"
        stopped = await agent.call("stop_operation", operation_id=op)
        assert stopped["ok"] and stopped["ships"] == ["SHIP-1"]
        assert await agent.call("operations") == []
        assert (await agent.call("operations", finished=True))[0]["status"] == "stopped"


async def test_member_tools_add_remove_move():
    async with running_hq() as hq, agent_for(hq) as agent:
        a = await park(hq, "SHIP-1", A)
        added = await agent.refused("add_ships", operation_id=a, ships=["SHIP-2"])  # a station takes one ship
        assert added["code"]
        removed = await agent.refused("remove_ships", operation_id=a, ships=["SHIP-1"])
        assert removed["code"] == "role_not_live" and removed["http"] == 409
        assert (await agent.refused("operation_sites", operation_id=a))["code"] == "no_sites"
        moved = await agent.refused("move_ships", operation_id=a, ships=["SHIP-1"], to_operation_id="nope")
        assert moved["code"]


async def test_automation_rule_tools():
    async with running_hq() as hq, agent_for(hq) as agent:
        assert (await agent.call("automation"))["enabled"] is True
        assert (await agent.call("set_automation", enabled=False))["enabled"] is False
        rule = {"id": "r1", "name": "hold all", "match": {}, "do": {"hold": True}}
        added = await agent.call("add_rule", rule=rule)
        assert added["id"] == "r1"
        await agent.call("add_rule", rule={**rule, "id": "r2"}, position=0)
        assert [r["id"] for r in await agent.call("rules")] == ["r2", "r1"]
        assert [r["id"] for r in await agent.call("order_rules", rule_ids=["r1", "r2"])] == ["r1", "r2"]
        assert (await agent.call("update_rule", rule_id="r1", changes={"enabled": False}))["enabled"] is False
        assert await agent.call("preview_rules", rule_id="r1") is not None
        assert await agent.call("preview_rules") is not None
        assert await agent.call("preview_rules", rule=rule) is not None
        assert (await agent.call("delete_rule", rule_id="r1"))["ok"]
        assert (await agent.refused("update_rule", rule_id="r1", changes={"enabled": True}))["code"] == "unknown_rule"


async def test_prospects_and_orders():
    async with running_hq() as hq, agent_for(hq) as agent:
        listed = await agent.call("prospects", limit=3)
        assert "assumptions" not in listed
        assert "assumptions" in await agent.call("prospects", detail=True)
        assert await agent.call("prospects", kind="trade") is not None
        assert await agent.call("ship_orders") == []
        refused = await agent.refused("buy_ships", ship_type="SHIP_PROBE", count=1, then={"job": "nope"})
        assert refused["code"]
