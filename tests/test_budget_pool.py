"""The trading and contracts budget (runtime/budget/pool.py): ranked by return, spilling into the main budget."""
from types import SimpleNamespace as NS

import pytest

from actors.contract_plan.score import contract_score
from runtime.budget import Budget, ClaimKind
from runtime.clock import FakeClock
from runtime.store import StateStore

C, S, G, T, F = ClaimKind.CONTRACT, ClaimKind.SHIP, ClaimKind.GATE, ClaimKind.TRADE, ClaimKind.FEED


def pooled(floor: int) -> Budget:
    budget = Budget(StateStore.in_memory().engine, FakeClock(), working_cash=10)
    budget.trade_floor = floor
    return budget


def test_ships_and_the_gate_leave_the_pool_and_trading_has_it_although_a_ship_waits():
    budget = pooled(6_000)
    assert not budget.ask("s", S, credits=10_000, need=5_000).ok and budget.room("g", G, 10_000) == 0
    assert budget.room("t", T, 10_000) == 6_000


def test_the_pool_is_ranked_by_return_and_the_queue_spills_into_the_main_budget_behind_ships():
    budget = pooled(6_000)
    budget.ask("low", T, credits=10_000, need=5_000, want=0, score=0.2)
    budget.ask("high", T, credits=10_000, need=5_000, want=0, score=0.9)
    assert budget.room("high", T, 10_000) == 6_000 + 4_000 - 0  # first in the pool, plus the main budget's spare
    assert budget.ask("high", T, credits=10_000, need=5_000, score=0.9).amount == 5_000
    assert budget.room("low", T, 10_000) == 1_000 + 4_000  # what high left of the pool, then the spare
    budget.ask("ship", S, credits=10_000, need=3_000, want=0)
    assert budget.room("low", T, 10_000) == 1_000 + 1_000  # the ship ranks before the queue's spill


def test_a_contract_that_does_not_fit_waits_for_the_pool_and_the_spare():
    budget = pooled(6_000)
    assert budget.ask("c", C, credits=10_000, need=20_000, want=12_000, minimum=1, score=0.5).amount == 10_000


def test_a_feed_takes_the_main_budget_and_jumps_the_pool_queue_only_when_that_is_short():
    budget = pooled(6_000)
    budget.ask("t", T, credits=10_000, need=9_000, want=0, score=5.0)
    budget.ask("ship", S, credits=10_000, need=4_000, want=0)
    assert budget.room("f", F, 10_000) == 6_000  # the main budget is all the ship's: the pool, ahead of its queue
    assert budget.room("f", F, 20_000) == 20_000 - 4_000


def test_a_contract_ranks_at_one_and_a_half_times_its_return_on_the_goods():
    term = NS(tradeSymbol="IRON", unitsRequired=100)
    state = NS(deliveries=[term], sellers={"IRON": "A"}, prices_seen={"A": {"IRON": 100}},
               on_accepted=2_000, on_fulfilled=12_000)
    assert contract_score(state) == pytest.approx(1.5 * 0.4)
    state.prices_seen = {}
    assert contract_score(state) == 0.0
