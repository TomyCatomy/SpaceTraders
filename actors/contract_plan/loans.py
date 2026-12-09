"""Borrowing buyers: when the goods to buy need more than the plan's holds, ask for up to `borrow` more ships."""
import math
from datetime import timedelta

from actors.contract_plan.sources import _open_goods
from actors.contract_plan.state import ContractPlanState
from runtime.actor import StepContext
from runtime.leases import ship_lease

BORROW_WAIT = timedelta(seconds=60)  # how long the plan waits for lent ships before going on with what it has
OFFER_GRACE = timedelta(seconds=30)  # how much longer it waits for a lent ship whose lender's copy is still ending
OFFER_RECHECK = timedelta(seconds=3)


def _ask_to_borrow(s: ContractPlanState, ctx: StepContext) -> bool:
    """Once per plan, before the suppliers are built: how many more holds the bought goods need (at the hauler's
    hold size), at most `borrow`. True if it asks (the plan then waits in BORROW)."""
    if s.borrow_asked or s.borrow <= 0:
        return False
    s.borrow_asked = True
    units = sum(t.unitsRequired - t.unitsFulfilled for t in _open_goods(s) if t.tradeSymbol not in s.mines)
    holds = math.ceil(units / max(1, s.cargo_capacity)) - 1 - len(s.buyers)
    s.borrow_wanted = max(0, min(s.borrow, holds))
    if s.borrow_wanted == 0:
        return False
    s.borrow_until = ctx.clock.now() + BORROW_WAIT
    s.busy_until, s.awaiting_nudge = s.borrow_until, True
    return True


def _take_offered(s: ContractPlanState, ctx: StepContext) -> bool:
    """The lent ships that are free become buyers (leased with this step's commit). One still leased (its lender's
    copy is ending) is waited for, re-checked every OFFER_RECHECK until BORROW_WAIT + OFFER_GRACE after asking; then
    it is left to the lender. True while some are waited for."""
    leases = getattr(ctx.supervisor, "leases", None)
    free = [ship for ship in s.offered
            if leases is None or not leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)})]
    s.buyers, s.borrowed = [*s.buyers, *free], [*s.borrowed, *free]
    s.offered = [ship for ship in s.offered if ship not in free]
    if s.offered and s.borrow_until is not None and ctx.clock.now() < s.borrow_until + OFFER_GRACE:
        s.busy_until, s.awaiting_nudge = ctx.clock.now() + OFFER_RECHECK, True
        return True
    s.offered, s.borrow_wanted, s.busy_until = [], 0, None
    return False
