"""The haul script's own budget: its size, its place among the others, and that purchases draw from it."""
from dataclasses import replace
from datetime import UTC, datetime

from support.haul import CONFIG, FREIGHTER, controller, haul_hq, server, ticking

from runtime.budget import Budget, BudgetSpec, ClaimKind
from runtime.clock import FakeClock
from runtime.store import StateStore
from scripts.common.earning.trade_budget import trading_body
from scripts.common.haul.budget import FUNDING, NAME, PREFIX, PRIORITY, ROUTES, HaulBudget, target
from scripts.common.haul.claimed import Claimed, Claims
from scripts.common.haul.record import Running, State


def test_it_is_sized_to_the_ships_and_to_a_share_of_the_credits():
    cfg = replace(CONFIG, max_cost=4_000_000, cash_share=0.5)
    assert target(cfg, 5, 100_000_000) == 20_000_000
    assert target(cfg, 5, 10_000_000) == 5_000_000
    assert target(cfg, 0, 10_000_000) == 0
    assert target(replace(cfg, budget_per_ship=1_000_000, budget_share=0.1), 5, 30_000_000) == 3_000_000


async def _budgets(hq) -> dict:
    return {b["name"]: b for b in (await hq._http.get("/budget/budgets")).json()}


async def test_the_budget_is_kept_drawn_from_and_removed(tmp_path):
    found, cfg = server(), [CONFIG]
    async with haul_hq(found) as hq:
        script = controller(hq, found, tmp_path, lambda: cfg[0])
        await ticking(script, lambda: script.state.legs)
        budget = (await _budgets(hq))[NAME]
        assert budget["target"] == 1_000_000 and budget["routes"][0]["key_prefix"] == "trade:haul:"
        sent = (await hq._http.get(f"/actors/{script.state.legs[FREIGHTER].actor_id}")).text
        assert '"ref":"haul"' in sent.replace(" ", "")

        await ticking(script, lambda: script.state.hauls)
        cfg[0] = replace(CONFIG, enabled=False)
        await ticking(script, lambda: not script.state.legs)
        await script.tick()
        assert NAME not in await _budgets(hq)

    assert script.state.budget == 0 and script.state.hauls[0].actual > 0


async def test_switched_off_purchases_carry_no_tag(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        script = controller(hq, found, tmp_path, lambda: replace(CONFIG, budget=False))
        await ticking(script, lambda: script.state.legs)
        sent = (await hq._http.get(f"/actors/{script.state.legs[FREIGHTER].actor_id}")).text

        assert NAME not in await _budgets(hq) and '"ref":"haul"' not in sent.replace(" ", "")


async def test_a_purchase_the_budget_holds_back_is_said_until_it_is_paid(caplog):
    class Hq:
        waiting = "wants 49000 of 0 credits"

        async def budget_claims(self):
            return Claims(claims=[Claimed(key=f"{PREFIX}buyer", owner="order-1", waiting=self.waiting),
                                  Claimed(key="trade:shuttle", owner="other", waiting="short")])

    now = datetime(2026, 1, 1, tzinfo=UTC)
    leg = Running(actor_id="order-1", side="buy", buy="X1-A-M", sell="X1-H-M", goods=["IRON"], expected=0, requests=0,
                  started_at=now)
    state, hq = State(started_at=now, legs={FREIGHTER: leg}), Hq()
    await HaulBudget(hq).note_waiting(state)
    await HaulBudget(hq).note_waiting(state)
    assert state.notes == {FREIGHTER: "waiting for money: wants 49000 of 0 credits"}
    assert caplog.text.count("waiting for money") == 1

    hq.waiting = None
    await HaulBudget(hq).note_waiting(state)
    assert state.notes == {}


def test_the_claim_draws_from_haul_first_and_never_waits_for_it(tmp_path):
    """Against the live set: trading takes any TRADE claim, expansion all the rest."""
    haul = {"target": 1_000, "priority": PRIORITY, "funding": FUNDING, "routes": ROUTES}
    trading = trading_body(10, 100, [], {})
    expansion = {"target": 10_000, "priority": 1, "funding": 0,
                 "routes": [{"kind": "SHIP"}, {"kind": "TRADE", "main_first": True, "jumps": True}]}
    budget = Budget(StateStore.in_memory().engine, FakeClock())
    for name, body in (("haul", haul), ("trading", trading), ("expansion", expansion)):
        body = {k: v for k, v in body.items() if k not in ("cargo", "profit_cargo_kinds", "cargo_kinds")}
        budget.define(BudgetSpec(name=name, **body))
    assert budget.room("expand:ship", ClaimKind.SHIP, 10_000) == 8_000  # haul's money is kept from expansion
    assert budget.ask(f"{PREFIX}a", ClaimKind.TRADE, 10_000, 1_000).ok
    assert budget.room("trade:shuttle", ClaimKind.TRADE, 10_000) == 9_000  # trading's 1,000 is untouched
    assert budget.ask(f"{PREFIX}b", ClaimKind.TRADE, 10_000, 5_000).ok  # over the budget: paid from the others
