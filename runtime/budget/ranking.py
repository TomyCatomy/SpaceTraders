"""Ranking and granting, pure (no database, no clock): who comes first and what a claim may reserve.

Rank: CONTRACT, then SHIP, then GATE (`TIERS`); within a kind the higher `score` (expected net per hour per credit)
first, then the older claim. TRADE is outside the order.

A claim asks for `want` credits now (at least `minimum`) while it needs `need` in all. With `credits` the agent has:
- `free` = credits less what the OTHER claims have reserved (a reservation is never counted twice);
- `ahead` = what the claims ranked before it still need beyond their reservations (strict priority: a ship waits
  for the contract's goods, whether or not the cash pays for them yet);
- a ranked claim may reserve up to `free - ahead - floor`; the floor is 0 for a CONTRACT whose whole need the cash
  pays (so a contract is never left half bought), else the larger of the claim's own `keep` and `working_cash`
  (the cash trading compounds from; a contract short of cash buys only above it);
- with a `trade_floor` (one budget for trading and contracts) the rules of pool.py apply instead;
- a TRADE claim is behind every ranked claim, but only the ones the cash can pay in full: if `free` covers `ahead`
  it gets the rest, otherwise all of `free` (waiting would not fund them, trading will). No floor.
A claim never loses what it already reserved.
"""
from dataclasses import dataclass
from datetime import datetime

from runtime.budget.kinds import TIERS, ClaimKind
from runtime.budget.pool import pooled_available


@dataclass(frozen=True)
class Claim:
    key: str
    kind: ClaimKind
    need: int
    reserved: int
    keep: int
    score: float | None
    created_at: datetime
    owner: str | None = None
    reason: str = ""
    waiting: str | None = None
    asked_at: datetime | None = None

    @property
    def open(self) -> int:
        """What it still needs beyond its reservation."""
        return max(0, self.need - self.reserved)


def rank_key(claim: Claim) -> tuple:
    return TIERS[claim.kind], -(claim.score or 0.0), claim.created_at, claim.key


def ranked(claims: list[Claim]) -> list[Claim]:
    """The claims in rank order, the TRADE ones last (oldest first)."""
    order = sorted((c for c in claims if c.kind in TIERS), key=rank_key)
    return order + sorted((c for c in claims if c.kind not in TIERS), key=lambda c: (c.created_at, c.key))


def ahead_of(claims: list[Claim], me: Claim) -> int:
    """What the claims ranked before `me` still need (every ranked claim, for a TRADE one)."""
    if me.kind not in TIERS:
        return sum(c.open for c in claims if c.kind in TIERS)
    return sum(c.open for c in claims if c.key != me.key and c.kind in TIERS and rank_key(c) < rank_key(me))


def free_for(claims: list[Claim], me: Claim, credits: int) -> int:
    return credits - sum(c.reserved for c in claims if c.key != me.key)


def available(claims: list[Claim], me: Claim, credits: int, working_cash: int, trade_floor: int | None = None) -> int:
    """The most `me` may hold reserved now (at least what it holds)."""
    if trade_floor is not None:
        return pooled_available(claims, me, credits, trade_floor)
    free, ahead = free_for(claims, me, credits), ahead_of(claims, me)
    if me.kind is ClaimKind.FEED:  # its loss cap bounds it: whatever is not reserved
        room = free
    elif me.kind not in TIERS:
        room = free - ahead if free >= ahead else free
    else:
        full = me.kind is ClaimKind.CONTRACT and me.need <= free - ahead
        room = free - ahead - (0 if full else max(me.keep, working_cash))
    return max(me.reserved, room)


def blockers(claims: list[Claim], me: Claim) -> list[Claim]:
    """The claims ranked before `me` that still need credits, in rank order."""
    before = [c for c in ranked(claims) if c.key != me.key and c.open > 0]
    if me.kind not in TIERS:
        return [c for c in before if c.kind in TIERS]
    return [c for c in before if rank_key(c) < rank_key(me)]


def waiting_reason(claims: list[Claim], me: Claim, credits: int, wanted: int) -> str:
    """Why `me` cannot reserve `wanted` now (for HQ and the spender's own note)."""
    others = sum(c.reserved for c in claims if c.key != me.key)
    ahead = [f"{c.reason or c.key} ({c.open})" for c in blockers(claims, me)]
    text = f"wants {wanted} of {credits} credits; {others} reserved by others"
    return text + (f"; behind {', '.join(ahead[:3])}" if ahead else "") + f"; keeps {max(me.keep, 0)} back"
