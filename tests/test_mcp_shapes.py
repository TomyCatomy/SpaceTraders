"""MCP: both shapes of `ships` in start_operation and add_ships, `site` for `waypoint`, one-step moves."""
from support.allocation import start_pool
from support.dispatcher import wait_for
from support.extraction import AST, seed, world
from support.hq import running_hq
from support.mcp import agent_for

SLOT = {"extractor": [{"ship": "M1", "site": AST}], "store": [{"ship": "ST1", "site": AST}], "transport": ["T1"]}


async def test_start_operation_takes_a_plain_list_with_a_role_as_well_as_role_to_list():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        bad = await agent.refused("start_operation", kind="extraction", ships=["T1"])
        assert bad["code"] == "bad_arguments" and "role" in bad["error"]
        op = await agent.call("start_operation", kind="extraction", ships=SLOT)
        assert {(m["ship"], m["role"]) for m in await agent.call("operation_ships", operation_id=op["id"])} >= {
            ("M1", "extractor"), ("ST1", "store"), ("T1", "transport")}
        listed = await agent.call("start_operation", kind="station", ships=["SV"], role="ship",
                                  params={"waypoint": AST, "stay": True})
        assert listed["kind"] == "station"


async def test_add_ships_takes_role_to_list_too_and_site_names_the_waypoint():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        crew = {"extractor": [{"ship": "M1", "site": AST}]}
        op = (await agent.call("start_operation", kind="extraction", ships=crew))["id"]
        await wait_for(lambda: hq.supervisor.get(op).sizing, limit=100_000)
        added = await agent.call("add_ships", operation_id=op, ships={"store": [{"ship": "ST1", "site": AST}],
                                                                       "transport": ["T1"]})
        assert [a["ok"] for a in added] == [True, True] and {s for a in added for s in a["ships"]} == {"ST1", "T1"}
        by_site = await agent.call("set_site_sale", operation_id=op, site=AST, sale="transport")
        assert by_site["ok"]
        for args, text in (({}, "give `waypoint`"), ({"waypoint": AST, "site": "X1-OTHER-A"}, "differ")):
            bad = await agent.refused("set_site_sale", operation_id=op, sale="transport", **args)
            assert bad["code"] == "bad_arguments" and text in bad["error"]


async def test_add_ships_moves_a_ship_out_of_its_operation_in_one_step():
    async with running_hq() as hq, agent_for(hq) as agent:
        one = await start_pool(hq.dispatcher, ["SHIP-1"])
        await wait_for(lambda: hq.dispatcher.fleet_ship("SHIP-1")["state"] == "working")
        other = await start_pool(hq.dispatcher, ["SHIP-2"])
        refused = await agent.refused("add_ships", operation_id=other, ships=["SHIP-1"])
        assert refused["fix"][0]["path"] == f"/operations/{one}/ships/move"
        moved = await agent.call("add_ships", operation_id=other, ships=["SHIP-1"], from_operation_id=one)
        assert moved["ok"] and "SHIP-1" in moved["ships"]
        assert any(m["ship"] == "SHIP-1" for m in await agent.call("operation_ships", operation_id=other))


async def test_extraction_sites_pages_with_offset_and_filters_by_type():
    async with running_hq(server=world()) as hq, agent_for(hq) as agent:
        seed(hq.cache)
        every = await agent.call("extraction_sites", system="X1-TEST")
        first = await agent.call("extraction_sites", system="X1-TEST", limit=1)
        later = await agent.call("extraction_sites", system="X1-TEST", offset=1)
        assert len(first) >= 1 and [r["waypoint"] for r in later] == [r["waypoint"] for r in every][1:]
        assert await agent.call("extraction_sites", system="X1-TEST", type="GAS_GIANT") == []
