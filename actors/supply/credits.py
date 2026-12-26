"""BuyGood and credits: every lot is sized to what the agent can afford, and a buyer short of credits waits.
A buyer with a `budget` tag (contract goods, gate materials) also asks the budget (runtime/budget/) for every lot:
the credits it may spend are what the budget reserves for it, ranked against the other spenders; it registers its
claim as soon as it knows the ship (`register_claim`) and gives it back when it is done (`release_claim`).

A contract's goods are paid for from the same credits the rest of the fleet spends, so credits may run out while an
accepted contract still needs goods. Failing then would give the contract up for want of a moment's cash, so the
buyer waits CREDITS_WAIT, re-reads the market and the credits, and carries on once one unit is affordable. The
credits come from the last purchase response (write-back) or a short-lived read (`CREDITS_MAX_AGE`); after a refused
purchase (4600) or a crash they are read fresh from the API. The waiting buyer is `parked()`, not stalled.
A gate buyer does not wait once it has some of the good aboard: it ends and the drop-off takes what it has
(`delivers_short`); its next batch buys the rest.
"""
from datetime import timedelta

from actors.fetch import FetchAgentState
from actors.supply.buy_state import BuyGoodState, BuyPhase
from runtime.actor import Call, Outcome, StepContext
from runtime.budget import ClaimKind
from runtime.state import finished_sub

CREDITS_WAIT = timedelta(seconds=60)  # between checks while the agent cannot afford one unit
CREDITS_MAX_AGE = timedelta(seconds=10)  # how old cached credits may be for the check, unless `recheck`
DEFAULT_PRICE_HINT = 100  # the unit price a claim is sized with before any is known


async def buy_fetch_credits(s: BuyGoodState, ctx: StepContext) -> Outcome:
    max_age = None if s.recheck else CREDITS_MAX_AGE
    return Call(FetchAgentState(max_age=max_age), then=BuyPhase.SAW_CREDITS)


async def buy_saw_credits(s: BuyGoodState, ctx: StepContext) -> Outcome:
    s.credits, s.recheck = finished_sub(s, FetchAgentState).result.credits, False
    return BuyPhase.BUY


def claim_key(s: BuyGoodState) -> str:
    return s.budget.key(s.actor_id)


def _remaining(s: BuyGoodState) -> int:
    return max(0, s.start_held + s.units - s.held) if s.start_held is not None else s.units


def _unit_price(s: BuyGoodState, ctx: StepContext) -> int:
    """The price to size the claim with: the one just read, else the last it could not afford, else the cache's."""
    if s.price or s.price_seen:
        return s.price or s.price_seen
    reader = getattr(ctx.cache, "reader", None)
    known = [p.purchase_price for p in reader.prices(s.good)] if hasattr(reader, "prices") else []
    return min(known, default=DEFAULT_PRICE_HINT)


def register_claim(s: BuyGoodState, ctx: StepContext) -> None:
    """Make the claim (what the batch still needs) known to the budget, before any lot is asked for."""
    if ctx.budget is not None and s.budget is not None and _remaining(s) > 0:
        need = _remaining(s) * _unit_price(s, ctx)
        ctx.budget.ask(claim_key(s), s.budget.kind, s.credits or 0, need, want=0,
                       score=s.budget.score, reason=s.budget.reason or f"{s.good} for {s.budget.ref}")


def release_claim(s: BuyGoodState, ctx: StepContext) -> None:
    if ctx.budget is not None and s.budget is not None:
        ctx.budget.release(claim_key(s))


def affordable_units(s: BuyGoodState, lot: int, ctx: StepContext) -> int:
    """How many of a lot of `lot` units the credits (and the budget's reservation for them) pay for."""
    if ctx.budget is None or s.budget is None:
        return s.credits // s.price
    grant = ctx.budget.ask(claim_key(s), s.budget.kind, s.credits, _remaining(s) * s.price, want=lot * s.price,
                           minimum=s.price, score=s.budget.score,
                           reason=s.budget.reason or f"{s.good} for {s.budget.ref}")
    s.budget_note = grant.waiting
    # A reservation can outlast the credits (a crash lost a purchase's `paid`): never ask for more than there is.
    return min(grant.amount, s.credits) // s.price


def paid(s: BuyGoodState, ctx: StepContext, amount: int) -> None:
    """The purchase left the account: its credits are no longer held."""
    if ctx.budget is not None and s.budget is not None:
        ctx.budget.spent(claim_key(s), amount)


def delivers_short(s: BuyGoodState) -> bool:
    """A gate buyer short of credits with some of the good aboard is done: it delivers that rather than wait."""
    return s.held > 0 and s.budget is not None and s.budget.kind is ClaimKind.GATE


def wait_for_credits(s: BuyGoodState, ctx: StepContext) -> Outcome:
    """Cannot afford one unit at the price seen: give the market's turn back, wait, and look again."""
    s.waiting_credits, s.price_seen = True, s.price
    s.trading, s.price, s.credits = False, None, None
    s.busy_until = ctx.clock.now() + CREDITS_WAIT
    return BuyPhase.TURN if s.limited() else BuyPhase.MARKET
