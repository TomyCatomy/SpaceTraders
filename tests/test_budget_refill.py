"""A budget with an allowance per period, and one-time drops: what it holds, how it is spent, and that it lasts."""
from sqlalchemy.orm import Session

from runtime.budget import Budget, BudgetSpec, ClaimKind, Route
from runtime.budget.stored import SpecRow
from runtime.clock import FakeClock
from runtime.store import StateStore

PROBES = [Route(kind=ClaimKind.SHIP, key_prefix="ship:SHIP_PROBE:")]
KEY = "ship:SHIP_PROBE:a"


def _book(**fields):
    store, clock = StateStore.in_memory(), FakeClock()
    budget = Budget(store.engine, clock)
    budget.define(BudgetSpec(name="explore", target=50_000, routes=PROBES, priority=3, **fields))
    return budget, store, clock


def _buy(budget, price, key=KEY):
    budget.ask(key, ClaimKind.SHIP, 1_000_000, price)
    budget.spent(key, price)
    budget.release(key)


def _spec(budget) -> BudgetSpec:
    return next(s for s in budget.listed() if s.name == "explore")


def test_without_a_period_the_target_is_back_at_once():
    budget, _, _ = _book()
    _buy(budget, 40_000)
    assert (_spec(budget).balance, _spec(budget).cash_target) == (None, 50_000)


def test_an_allowance_is_topped_up_once_a_period_and_does_not_pile_up():
    budget, _, clock = _book(refill_seconds=3600)
    _buy(budget, 34_000)
    assert (_spec(budget).balance, _spec(budget).cash_target) == (16_000, 16_000)
    clock.advance(3540)
    assert _spec(budget).balance == 16_000
    clock.advance(60)
    assert _spec(budget).balance == 50_000
    clock.advance(18000)
    assert _spec(budget).balance == 50_000


def test_a_drop_goes_above_the_target_stays_until_spent_and_is_used_after_the_allowance():
    budget, _, clock = _book(refill_seconds=3600)
    budget.drop("explore", 50_000, "h1")
    budget.drop("explore", 50_000, "h1")  # sent again: nothing
    assert _spec(budget).cash_target == 100_000
    _buy(budget, 60_000)
    assert (_spec(budget).balance, _spec(budget).drop) == (0, 40_000)
    clock.advance(10800)
    assert (_spec(budget).balance, _spec(budget).drop) == (50_000, 40_000)
    assert budget.drop("nothing", 1, "x") is None


def test_an_immediate_budgets_drop_is_what_spending_uses_up():
    budget, _, _ = _book()
    budget.drop("explore", 30_000, "a")
    _buy(budget, 20_000)
    assert (_spec(budget).drop, _spec(budget).cash_target) == (10_000, 60_000)


def test_the_cash_held_is_what_is_left_and_other_requests_do_not_use_it_up():
    budget, _, _ = _book(refill_seconds=3600)
    assert budget.room("ship:FREIGHTER:x", ClaimKind.SHIP, 80_000) == 30_000
    _buy(budget, 34_000)
    _buy(budget, 10_000, key="ship:FREIGHTER:x")
    assert _spec(budget).balance == 16_000
    assert budget.room("ship:FREIGHTER:x", ClaimKind.SHIP, 80_000) == 64_000


def test_it_lasts_over_a_restart_and_a_redefinition():
    budget, store, clock = _book(refill_seconds=3600)
    budget.drop("explore", 5_000, "a")
    _buy(budget, 34_000)
    again = Budget(store.engine, clock)
    again.define(BudgetSpec(name="explore", target=50_000, routes=PROBES, priority=3, refill_seconds=3600))
    assert (_spec(again).balance, _spec(again).drop, _spec(again).drop_id) == (16_000, 5_000, "a")
    again.define(BudgetSpec(name="explore", target=10_000, refill_seconds=3600))
    assert _spec(again).balance == 10_000
    again.define(BudgetSpec(name="explore", target=10_000))
    assert (_spec(again).balance, _spec(again).drop) == (None, 5_000)


def test_a_budget_stored_before_periods_loads_as_an_immediate_one():
    _, store, clock = _book()
    with Session(store.engine) as session, session.begin():
        session.merge(SpecRow(name="old", spec='{"name": "old", "target": 700, "funding": 2}'))
    old = Budget(store.engine, clock).specs["old"]
    assert (old.refill_seconds, old.balance, old.drop, old.cash_target) == (0, None, 0, 700)
