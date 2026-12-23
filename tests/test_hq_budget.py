"""GET /budget and the budget's attention items in GET /overview."""
from support.hq import running_hq

from runtime.budget import ClaimKind


async def test_without_a_budget_the_route_answers_503_in_the_uniform_error_shape():
    async with running_hq() as hq:
        response = await hq.http.get("/budget")
        body = response.json()
        assert response.status_code == 503 and body["ok"] is False and body["code"] == "budget_unavailable"
        assert body["error_kind"] == "unavailable" and body["fix"] == [] and body["blocked_by"] == []


async def test_an_empty_budget_shows_the_credits_and_no_claims():
    async with running_hq(with_budget=True) as hq:
        body = (await hq.http.get("/budget")).json()
        assert body == {"credits": None, "reserved": 0, "free": None, "working_cash": 0, "claims": []}


async def test_claims_come_in_rank_order_with_their_reasons():
    async with running_hq(with_budget=True) as hq:
        hq.budget.ask("contract:C1:b", ClaimKind.CONTRACT, 10_000, need=8_000, want=5_000, minimum=1, reason="goods")
        hq.budget.ask("ship:a", ClaimKind.SHIP, 10_000, need=4_000, score=0.1, reason="ship probe (assumed)")
        hq.budget.ask("trade:t", ClaimKind.TRADE, 10_000, need=500, minimum=0, reason="trade round")
        body = (await hq.http.get("/budget")).json()
        assert [(c["rank"], c["key"], c["kind"]) for c in body["claims"]] == [
            (1, "contract:C1:b", "CONTRACT"), (2, "ship:a", "SHIP"), (None, "trade:t", "TRADE")]
        contract, ship, trade = body["claims"]
        assert contract["reserved"] == 5_000 and contract["waiting"] is None and contract["reason"] == "goods"
        assert ship["reserved"] == 0 and "behind" in ship["waiting"] and ship["score"] == 0.1
        assert trade["reserved"] == 500 and body["reserved"] == 5_500


async def test_a_claim_waiting_for_cash_is_an_attention_item_with_a_fix():
    async with running_hq(with_budget=True) as hq:
        hq.budget.ask("contract:C1:b", ClaimKind.CONTRACT, 1_000, need=9_000, want=0, reason="contract C1 goods")
        hq.budget.ask("ship:a", ClaimKind.SHIP, 1_000, need=500, reason="ship probe")
        items = [i for i in (await hq.http.get("/overview")).json()["attention"] if i["code"] == "waiting_on_cash"]
        [item] = items
        assert item["subject"] == {"kind": "budget", "id": "ship:a"} and "rank 2" in item["message"]
        assert item["fix"][0]["path"] == "/budget" and item["fix"][0]["method"] == "GET"


async def test_a_claim_can_be_cancelled_over_http():
    async with running_hq(with_budget=True) as hq:
        hq.budget.ask("ship:a", ClaimKind.SHIP, 10_000, need=4_000)
        body = (await hq.http.delete("/budget/claims/ship:a")).json()
        assert body["claims"] == [] and body["reserved"] == 0
        again = await hq.http.delete("/budget/claims/ship:a")
        assert again.status_code == 404 and again.json()["code"] == "no_claim"
