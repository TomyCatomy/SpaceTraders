"""JumpTo and the budget: the ANTIMATTER is a JUMP claim, asked before anything moves.

The claim (`jump:hauler:{actor_id}` for a ship with a hold, else
`jump:probe:{actor_id}`) is routed like any other (runtime/budget/specs.py), so a budget can pay for jumps;
without one the default budget ranks it first. Short of credits the ship waits where it is, at the gate it would jump
from, and asks again; the claim is released once the jump is made (or found made), or when its owner ends.
"""
from datetime import timedelta

from actors.jump.links import DEFAULT_ANTIMATTER_PRICE
from actors.jump.state import JumpState
from actors.jump.view import antimatter_price
from runtime.actor import StepContext
from runtime.budget import ClaimKind

CREDITS_WAIT = timedelta(seconds=60)
PRICE_MARGIN = 1.05  # ANTIMATTER gets dearer with each purchase
SCORE = 1.0  # ahead of ship purchases in a budget's queue (their scores are far below): it unblocks a ship


def claim_key(s: JumpState) -> str:
    return f"jump:hauler:{s.actor_id}" if s.hauls else f"jump:probe:{s.actor_id}"


def ask_for_jump(s: JumpState, ctx: StepContext, credits: int) -> bool:
    """Hold the jump's price. False: not granted (`s.waiting` says why)."""
    reader = getattr(ctx.cache, "reader", None)
    price = antimatter_price(reader, s.location) if reader is not None else None
    need = round((price or DEFAULT_ANTIMATTER_PRICE) * PRICE_MARGIN)
    grant = ctx.budget.ask(claim_key(s), ClaimKind.JUMP, credits, need, score=SCORE,
                           reason=f"jump {s.ship} {s.location} -> {s.gate}")
    s.waiting = grant.waiting
    return grant.ok


def release_claim(s: JumpState, ctx: StepContext) -> None:
    if ctx.budget is not None:
        if s.antimatter is not None:
            ctx.budget.spent(claim_key(s), s.antimatter)  # so a budget with an allowance knows it is used
        ctx.budget.release(claim_key(s))
