"""BuyShips and the budget: a purchase is a SHIP claim, ranked by its expected payback per credit.

At the credits read of each yard visit the order asks for the ship's price. A refusal
(`budget_note`) skips the type like any unaffordable price, so the order ends and its claim goes with it; whoever
orders again (a target, the startup script) asks again. A grant is held until the purchase is made (`bought`) or
the order ends. Without a budget the price only has to be covered by the credits.
"""
from actors.buy_ships.state import BuyShipsState
from runtime.actor import StepContext
from runtime.budget import ClaimKind, ship_score
from runtime.state.handover import HandJob


def claim_key(s: BuyShipsState) -> str:
    """Names the ship type, so a budget can be kept for some types only (a route's `key_prefix`)."""
    return f"ship:{s.target_type}:{s.actor_id}"


def _for_kind(s: BuyShipsState) -> str | None:
    """The kind of operation the ships are bought for, when `then` names a job (its earnings are measured)."""
    first = s.then[0] if isinstance(s.then, list) and s.then else s.then
    return first.job if isinstance(first, HandJob) else None


def ask_for_price(s: BuyShipsState, ctx: StepContext) -> None:
    """Ask the budget for the ship at `s.price` (credits as just read); sets `budgeted` and `budget_note`."""
    s.budgeted, s.budget_note = ctx.budget is not None, None
    if ctx.budget is None:
        return
    reader = getattr(ctx.cache, "reader", None)
    score, why = ship_score(reader, ctx.clock.now(), s.price, _for_kind(s))
    if s.claim not in (None, claim_key(s)):
        ctx.budget.release(s.claim)  # another type than last asked for
    s.claim = claim_key(s)
    grant = ctx.budget.ask(s.claim, ClaimKind.SHIP, s.credits, s.price, score=score,
                           reason=f"ship {s.target_type} at {s.price} ({why})")
    s.budget_note = grant.waiting


def bought(s: BuyShipsState, ctx: StepContext, price: int) -> None:
    """The purchase left the account: the claim is spent (the next type asks again)."""
    if ctx.budget is not None:
        ctx.budget.spent(s.claim or claim_key(s), price)
        ctx.budget.release(s.claim or claim_key(s))
        s.credits = None  # the next purchase asks again, with the credits read fresh
