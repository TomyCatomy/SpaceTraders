"""The routes and MCP tools for the budgets beside the default one, and their restore after a restart."""
from unittest.mock import patch

from support.hq import running_hq
from support.mcp import agent_for

from actors.fetch import FetchAgentState
from models.agents.agent import Agent
from runtime.budget import Budget, BudgetSpec, ClaimKind
from runtime.clock import FakeClock
from runtime.store import StateStore

TRADING = {"target": 6_000, "routes": [{"kind": "TRADE", "compounds": True}]}


async def test_a_budget_is_created_replaced_listed_and_removed():
    async with running_hq(with_budget=True) as hq:
        made = await hq.http.put("/budget/budgets/trading", json=TRADING)
        assert made.status_code == 200 and made.json()["name"] == "trading" and made.json()["held"] == 0
        await hq.http.put("/budget/budgets/trading", json={**TRADING, "target": 7_000})
        await hq.http.put("/budget/budgets/aside", json={"target": 100})
        listed = (await hq.http.get("/budget/budgets")).json()
        assert [(s["name"], s["target"]) for s in listed] == [("aside", 100), ("trading", 7_000)]
        left = await hq.http.delete("/budget/budgets/aside")
        assert [s["name"] for s in left.json()] == ["trading"]


async def test_an_allowance_and_a_drop_show_like_the_other_fields_and_a_replacement_keeps_them():
    async with running_hq(with_budget=True) as hq:
        body = {"target": 50_000, "refill_seconds": 3600}
        made = (await hq.http.put("/budget/budgets/explore", json=body)).json()
        assert (made["refill_seconds"], made["balance"], made["drop"]) == (3600, 50_000, 0)
        for _ in range(2):  # the same drop sent again adds nothing
            dropped = await hq.http.post("/budget/budgets/explore/drops", json={"amount": 9_000, "id": "a"})
        assert dropped.json()["drop"] == 9_000 and dropped.json()["dropped_at"]
        replaced = (await hq.http.put("/budget/budgets/explore", json=body)).json()
        assert (replaced["balance"], replaced["drop"]) == (50_000, 9_000)
        missing = await hq.http.post("/budget/budgets/nope/drops", json={"amount": 1, "id": "a"})
        assert missing.status_code == 404 and missing.json()["code"] == "no_budget"


async def test_refusals_have_the_uniform_error_shape():
    async with running_hq() as hq:
        assert (await hq.http.put("/budget/budgets/x", json=TRADING)).json()["code"] == "budget_unavailable"
    async with running_hq(with_budget=True) as hq:
        missing = await hq.http.delete("/budget/budgets/nope")
        assert missing.status_code == 404 and missing.json()["code"] == "no_budget"
        main = await hq.http.put("/budget/budgets/main", json=TRADING)
        assert main.status_code == 422 and main.json()["code"] == "reserved_name"
        for body in ({"target": -1}, {"target": 1, "nope": 2}, {"target": 1, "held": 5, "cargo": {}}):
            refused = await hq.http.put("/budget/budgets/x", json=body)
            assert refused.status_code == 422 and refused.json()["ok"] is False


async def test_held_money_stays_held_after_a_restart():
    store, clock = StateStore.in_memory(), FakeClock()
    Budget(store.engine, clock).define(BudgetSpec(name="aside", target=4_000))
    restored = Budget(store.engine, clock)
    assert restored.room("s", ClaimKind.SHIP, 10_000) == 6_000
    assert restored.remove("aside") and not restored.remove("aside")
    assert Budget(store.engine, clock).room("s", ClaimKind.SHIP, 10_000) == 10_000


async def test_the_room_of_a_request_leaves_what_a_budget_holds():
    async with running_hq(with_budget=True) as hq:
        unknown = (await hq.http.get("/budget/room", params={"key": "s", "kind": "SHIP"})).json()
        assert unknown == {"room": None}
        agent = Agent.model_validate(hq.server._agent_json())
        hq.cache.store(FetchAgentState(result=agent, fetched_at=hq.server.clock.now()))
        await hq.http.put("/budget/budgets/aside", json={"target": agent.credits - 500})
        assert (await hq.http.get("/budget/room", params={"key": "s", "kind": "SHIP"})).json() == {"room": 500}


async def test_hq_values_the_goods_aboard_that_count_towards_a_budget():
    cargo = {"ships": ["A", "B"], "destinations": {"B": "M", "F": "N"}, "per_unit": 50}
    body = {**TRADING, "cargo_kinds": ["multi_ship"], "cargo": cargo}
    async with running_hq(with_budget=True) as hq:
        with patch("hq.routes.budgets.cargo_value", return_value=1_234) as value:
            made = await hq.http.put("/budget/budgets/trading", json=body)
        assert made.json()["held"] == 1_234 and hq.budget.specs["trading"].cash_target == 6_000 - 1_234
        assert value.call_args.args[3:] == (["A", "B", "F"], cargo["destinations"])
        assert value.call_args.kwargs == {"per_unit": 50}


async def test_the_mcp_tools_manage_budgets_and_cancel_funding():
    async with running_hq(with_budget=True) as hq, agent_for(hq) as tools:
        await tools.call("set_budget", name="aside", target=100)
        assert [s["name"] for s in await tools.call("budgets")] == ["aside"]
        await tools.call("delete_budget", name="aside")
        assert hq.budget.specs == {}
        hq.budget.ask("ship:a", ClaimKind.SHIP, 10_000, need=4_000)
        await tools.call("cancel_funding", key="ship:a")
        assert hq.budget.claims() == []
        assert (await tools.refused("cancel_funding", key="ship:a"))["code"] == "no_claim"
