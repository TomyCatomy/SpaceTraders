"""Budgets beside the default one (specs.py, waterfall.py), defined here as the trading budget the startup run uses."""
from types import SimpleNamespace as NS

import pytest

from actors.contract_plan.score import contract_score
from runtime.budget import Budget, BudgetSpec, ClaimKind, Route
from runtime.budget.cargo import cargo_value
from runtime.clock import FakeClock
from runtime.store import StateStore
from scripts.common.earning.trade_budget import ROUTES

C, S, G, T, F = ClaimKind.CONTRACT, ClaimKind.SHIP, ClaimKind.GATE, ClaimKind.TRADE, ClaimKind.FEED


def pooled(target: int, *more: BudgetSpec) -> Budget:
    budget = Budget(StateStore.in_memory().engine, FakeClock())
    for spec in [BudgetSpec(name="trading", target=target, routes=ROUTES), *more]:
        budget.define(spec)
    return budget


def test_ships_and_the_gate_leave_the_budget_and_trading_has_it_although_a_ship_waits():
    budget = pooled(6_000)
    assert not budget.ask("s", S, credits=10_000, need=5_000).ok and budget.room("g", G, 10_000) == 0
    assert budget.room("t", T, 10_000) == 6_000


def test_a_queue_is_ranked_by_return_and_spills_into_the_default_budget_behind_ships():
    budget = pooled(6_000)
    budget.ask("low", T, credits=10_000, need=5_000, want=0, score=0.2)
    budget.ask("high", T, credits=10_000, need=5_000, want=0, score=0.9)
    assert budget.ask("high", T, credits=10_000, need=5_000, score=0.9).amount == 5_000
    assert budget.room("low", T, 10_000) == 1_000 + 4_000  # what high left of the budget, then the spare
    budget.ask("ship", S, credits=10_000, need=3_000, want=0)
    assert budget.room("low", T, 10_000) == 1_000 + 1_000  # the ship ranks before the queue's spill


def test_a_contract_that_does_not_fit_takes_the_budget_and_the_spare():
    budget = pooled(6_000)
    assert budget.ask("c", C, credits=10_000, need=20_000, want=12_000, minimum=1, score=0.5).amount == 10_000


def test_a_feed_takes_the_default_budget_and_jumps_the_queue_only_when_that_is_short():
    budget = pooled(6_000)
    budget.ask("t", T, credits=10_000, need=9_000, want=0, score=5.0)
    budget.ask("ship", S, credits=10_000, need=4_000, want=0)
    assert budget.room("f", F, 10_000) == 6_000
    assert budget.room("f", F, 20_000) == 20_000 - 4_000


def test_priority_picks_the_first_budget_and_funding_fills_it_first():
    spare = BudgetSpec(name="spare", target=8_000, routes=[Route(kind=ClaimKind.GATE)], priority=2, funding=5)
    budget = pooled(6_000, spare)
    assert budget.room("g", G, 10_000) == 8_000  # filled first; the default budget has nothing left
    assert budget.room("t", T, 10_000) == 2_000  # what the funding order left the trading budget
    budget.remove("spare")
    assert budget.room("t", T, 10_000) == 6_000 + 4_000


def test_goods_aboard_lower_the_cash_a_budget_holds():
    assert BudgetSpec(name="x", target=5_000, held=2_000).cash_target == 3_000


def test_a_contract_scores_its_return_on_the_goods():
    term = NS(tradeSymbol="IRON", unitsRequired=100)
    state = NS(deliveries=[term], sellers={"IRON": "A"}, prices_seen={"A": {"IRON": 100}},
               on_accepted=2_000, on_fulfilled=12_000)
    assert contract_score(state) == pytest.approx(0.4)
    state.prices_seen = {}
    assert contract_score(state) == 0.0


def test_a_cancelled_request_gives_its_credits_back_and_gets_no_more():
    budget = pooled(6_000)
    budget.ask("s", S, credits=20_000, need=5_000)
    assert budget.cancel("s") and budget.reserved() == 0
    again = budget.ask("s", S, credits=20_000, need=5_000)
    assert not again.ok and again.waiting == "cancelled" and budget.room("s", S, 20_000) == 0
    assert not budget.cancel("nothing")


def test_a_dear_load_counts_at_most_its_ships_hold():
    item = NS(symbol="DRUGS", units=40)
    ship = NS(value=NS(cargo=NS(capacity=40, inventory=[item])))
    buy = NS(kind="PURCHASE", units=40, good="DRUGS", actor_kind="trade", ship="S", amount=-160_000)
    reader = NS(ledger=lambda since, limit: [buy], ship=lambda symbol: ship if symbol == "S" else None)
    spec = BudgetSpec(name="x", target=1, cargo_kinds=["trade"])
    assert cargo_value(reader, spec, FakeClock().now(), ["S"], {}) == 160_000
    assert cargo_value(reader, spec, FakeClock().now(), ["S"], {}, per_unit=1_500) == 60_000


def test_a_budget_nothing_is_routed_to_is_money_held_back():
    budget = Budget(StateStore.in_memory().engine, FakeClock())
    budget.define(BudgetSpec(name="rainy_day", target=700))
    assert budget.ask("ship:a", ClaimKind.SHIP, 1_000, 400).waiting is not None
    assert budget.ask("ship:a", ClaimKind.SHIP, 1_000, 300).ok  # the 300 not held back
