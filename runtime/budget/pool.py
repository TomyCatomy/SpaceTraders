"""The trading and contracts budget, pure: one pool of `floor` credits beside the main budget (ships, gate).

- Trades and contracts share the pool, ranked by expected return on the money (`score`, a share: 0.4 = 40 %; a
  contract's is boosted where it is computed), then age.
- What the pool cannot pay may also come from the main budget, behind every ship and gate claim, in the same order.
- Ships and the gate never touch what of the pool its members have not reserved.
- A feed takes from the main budget; when that does not cover it, from the pool too, ahead of its queue.
"""
from runtime.budget.kinds import TIERS, ClaimKind

POOL = (ClaimKind.CONTRACT, ClaimKind.TRADE)
MAIN = (ClaimKind.SHIP, ClaimKind.GATE)


def _rank(claim) -> tuple:
    return -(claim.score if claim.score is not None else float("-inf")), claim.created_at, claim.key


def _order(claim) -> tuple:
    return TIERS[claim.kind], -(claim.score or 0.0), claim.created_at, claim.key


def unfilled(claims: list, me, floor: int) -> int:
    """What of the pool its other members have not reserved."""
    return max(0, floor - sum(c.reserved for c in claims if c.key != me.key and c.kind in POOL))


def pooled_available(claims: list, me, credits: int, floor: int) -> int:
    """The most `me` may hold reserved now, under a trading and contracts budget of `floor`."""
    others = [c for c in claims if c.key != me.key]
    free = credits - sum(c.reserved for c in others)
    left = unfilled(claims, me, floor)
    main = [c for c in others if c.kind in MAIN]
    if me.kind in MAIN:
        room = free - sum(c.open for c in main if _order(c) < _order(me)) - max(me.keep, left)
    elif me.kind is ClaimKind.FEED:
        room = min(free, left + max(0, free - left - sum(c.open for c in main)))
    else:
        room = min(free, _from_pool(others, me, free, left, sum(c.open for c in main)))
    return max(me.reserved, room)


def _from_pool(others: list, me, free: int, left: int, main_open: int) -> int:
    """A trade's or contract's share: of the pool after those ranked before it, then of what the main budget has
    spare. A queue the pool cannot pay does not stop trading, which is what earns the cash."""
    ahead = sum(c.open for c in others if c.kind in POOL and _rank(c) < _rank(me))
    if left >= ahead:
        pool, overflow = left - ahead, 0
    else:
        pool, overflow = (left if me.kind is ClaimKind.TRADE else 0), ahead - left
    return pool + max(0, free - left - main_open - overflow - me.keep)
