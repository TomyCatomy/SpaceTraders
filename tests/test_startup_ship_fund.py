"""The ship fund: filled after the trading budget, and only ship purchases draw from it."""
from support.startup_obs import observation, progress

from runtime.budget import Budget, BudgetSpec, ClaimKind
from runtime.clock import FakeClock
from runtime.db import sqlite_engine
from scripts.common.earning.trade_budget import FUNDING, PRIORITY, ROUTES
from scripts.startup.actions import wait
from scripts.startup.fuel_budget import FUNDING as FUEL
from scripts.startup.ship_fund import NAME, fund_body, fund_target


def _budget(tmp_path, trading: int) -> Budget:
    budget = Budget(sqlite_engine(tmp_path / "budget.db"), FakeClock())
    budget.define(BudgetSpec(name="fuel", target=50_000, funding=FUEL))
    budget.define(BudgetSpec(name="trading", target=trading, routes=ROUTES, funding=FUNDING, priority=PRIORITY))
    budget.define(BudgetSpec(name=NAME, **fund_body(105_000)))
    return budget


def _greedy(budget: Budget, credits: int) -> None:
    for kind in (ClaimKind.CONTRACT, ClaimKind.GATE, ClaimKind.FEED, ClaimKind.TRADE):
        budget.ask(f"{kind}:x", kind, credits, need=10_000_000, minimum=0)


def test_only_a_ship_purchase_gets_the_saved_money(tmp_path):
    budget = _budget(tmp_path, trading=100_000)
    _greedy(budget, 255_000)
    assert budget.ask("ship:a", ClaimKind.SHIP, 255_000, 100_000).ok
    assert budget.reserved() <= 255_000 - 50_000  # nothing is counted twice, the fuel stays


def test_the_trading_budget_is_filled_before_the_fund(tmp_path):
    budget = _budget(tmp_path, trading=200_000)
    assert budget.room("startup:ship", ClaimKind.SHIP, 255_000) == 5_000
    assert budget.room("trade:a", ClaimKind.TRADE, 255_000) == 200_000


def test_the_fund_holds_the_first_wanted_ship_and_goes_when_none_is_wanted():
    obs, run = observation(), progress()
    wanted = [wait("a", "x"), type(wait("b", "y"))("b", "y", wants=100_000)]
    assert fund_target(obs, run, wanted) == 105_000
    run.ship_fund = 105_000
    assert fund_target(obs, run, []) == 0
