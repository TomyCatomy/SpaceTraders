"""The MCP tools know the `supply_market` kind: operation_kinds lists it, start_operation starts it, patch_operation
changes its live params."""
from support.buy_ships import A1, world
from support.hq import running_hq
from support.mcp import agent_for

import actors.supply_market  # noqa: F401 - registers the supply_market job

PARAMS = {"market": A1, "good": "COPPER", "units": 1_000_000, "max_loss_per_unit": 100}


async def test_an_agent_lists_starts_and_patches_a_supply_market():
    server = world()
    server.add_good(A1, "COPPER", "EXPORT", price=50, volume=10)
    async with running_hq(server) as hq, agent_for(hq) as agent:
        kinds = await agent.call("operation_kinds")
        assert "supply_market" in {k["kind"] for k in kinds}
        schema = await agent.call("operation_kinds", kind="supply_market")
        assert {"market", "good", "units", "max_loss_per_unit"} <= set(schema["params_schema"]["properties"])
        started = await agent.call("start_operation", kind="supply_market", ships={"command": ["SHIP-1"]},
                                   params=PARAMS)
        op = started["id"]
        assert (await agent.call("pause_operation", operation_id=op))["ok"]
        one = await agent.call("operation", operation_id=op)
        assert one["kind"] == "supply_market" and one["params"]["market"] == A1 and one["ships"] == ["SHIP-1:command"]
        patched = await agent.call("patch_operation", operation_id=op, params={"max_total_loss": 1234})
        assert patched["id"] == op and hq.supervisor.get(op).max_total_loss == 1234
        refused = await agent.refused("patch_operation", operation_id=op, params={"units": 3})
        assert refused["http"] == 422
        assert (await agent.call("stop_operation", operation_id=op))["ok"]
