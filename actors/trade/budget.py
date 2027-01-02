"""A trade actor and the budget: the cash it plans with, and the credits its round holds.

The cash is what the budget leaves a trade claim (`Budget.room`: free credits, less what the ranked claims ahead still
need when the cash can pay them; all of it when it cannot, so trading compounds it). The plan's cost is reserved for
the round and given back as it is spent (`paid`) and when the round starts selling or ends (`settle`). Without a
budget (`ctx.budget` None) the cash is the credits.
"""
from actors.trade.state import TradeState
from runtime.actor import StepContext
from runtime.budget import ClaimKind


def claim_key(s: TradeState) -> str:
    return f"trade:{s.actor_id}"


def refresh_cash(s: TradeState, ctx: StepContext) -> None:
    """`s.cash` from the credits as last seen, never more than them: a reservation made while there was more (others
    have spent since) would otherwise plan a purchase the agent cannot pay."""
    if ctx.budget is None or s.credits is None:
        s.cash = None
    else:
        s.cash = min(s.credits, ctx.budget.room(claim_key(s), ClaimKind.TRADE, s.credits))


def reserve_round(s: TradeState, ctx: StepContext) -> None:
    """Hold the planned purchase's cost (as much of it as the cash allows) until it is bought."""
    if ctx.budget is not None and s.credits is not None and s.plan is not None:
        ctx.budget.ask(claim_key(s), ClaimKind.TRADE, s.credits, need=s.plan.cost, want=s.plan.cost, minimum=0,
                       score=s.plan.profit / max(1, s.plan.cost),
                       reason=f"trade {s.plan.good} {s.plan.buy_market} -> {s.plan.sell_market}")


def paid(s: TradeState, ctx: StepContext, amount: int) -> None:
    if ctx.budget is not None:
        ctx.budget.spent(claim_key(s), amount)


def settle(s: TradeState, ctx: StepContext) -> None:
    """Nothing is left to buy once the round sells or is dropped: give the reservation back."""
    if ctx.budget is not None and (s.plan is None or s.selling):
        ctx.budget.release(claim_key(s))
