"""A large savings budget set by hand holds back neither jumps nor the scripts' trade ships (seen live: 34 jumps
waited 53 minutes with 3M in the bank, and no trader was bought)."""
from runtime.budget import Budget, BudgetSpec, ClaimKind, Route
from runtime.clock import FakeClock
from runtime.store import StateStore
from scripts.common.earning import trade_budget
from scripts.expand import ExpandConfig
from scripts.expand.budget import expansion_body, fund_body

CREDITS = 3_000_000
BIG = "ship:SHIP_BULK_FREIGHTER:x"


def live(funding: int = 1) -> Budget:
    """The live budgets: the scripts' three, and "bigships", saving more than there is for one ship type."""
    budget = Budget(StateStore.in_memory().engine, FakeClock())
    budget.define(BudgetSpec(name="trading", target=200_000, routes=trade_budget.ROUTES,
                             priority=trade_budget.PRIORITY, funding=trade_budget.FUNDING))
    budget.define(BudgetSpec(name="ships", **fund_body(105_000, ExpandConfig())))
    budget.define(BudgetSpec(name="expansion", **expansion_body(CREDITS)))
    savings = Route(kind=ClaimKind.SHIP, key_prefix="ship:SHIP_BULK_FREIGHTER:")
    budget.define(BudgetSpec(name="bigships", target=4_400_000, routes=[savings], priority=2, funding=funding))
    budget.ask(BIG, ClaimKind.SHIP, CREDITS, need=4_400_000)  # its order: all or nothing, so it waits
    return budget


def _jump(budget: Budget, key: str):
    return budget.ask(key, ClaimKind.JUMP, CREDITS, need=5_300)


def test_jumps_are_paid_out_of_savings():
    budget = live()
    for key in ("jump:probe", "jump:hauler:trader"):
        grant = _jump(budget, key)
        assert grant.ok and grant.amount == 5_300, grant


def test_a_savings_budget_of_a_name_before_the_ship_funds_does_not_starve_it():
    budget = live()
    assert budget.ask("ship:SHIP_LIGHT_SHUTTLE:x", ClaimKind.SHIP, CREDITS, need=105_000).ok


def test_the_savings_keep_what_the_jumps_did_not_take():
    budget = live()
    _jump(budget, "jump:probe")
    saved = CREDITS - 200_000 - 105_000
    assert budget.room(BIG, ClaimKind.SHIP, CREDITS) == saved - 5_300  # never the same credits twice
    assert budget.room("ship:SHIP_PROBE:x", ClaimKind.SHIP, CREDITS) == 0  # only jumps borrow


def test_money_no_request_may_spend_is_not_lent_to_jumps():
    budget = Budget(StateStore.in_memory().engine, FakeClock())
    budget.define(BudgetSpec(name="fuel", target=CREDITS, funding=10))
    assert not _jump(budget, "jump:probe").ok
