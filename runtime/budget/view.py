"""What HQ shows of the budget: the credits, what is reserved and the claims in rank order, with reasons."""
from pydantic import BaseModel

from runtime.budget.book import Budget
from runtime.budget.ranking import Claim


class ClaimView(BaseModel):
    rank: int | None  # None: not ranked (a trade round's working cash)
    key: str
    kind: str
    owner: str | None
    need: int
    reserved: int
    keep: int
    score: float | None
    reason: str
    waiting: str | None  # why it holds less than it asked for, if it does


class BudgetView(BaseModel):
    credits: int | None
    reserved: int
    free: int | None
    working_cash: int
    claims: list[ClaimView]


def budget_view(budget: Budget, credits: int | None) -> BudgetView:
    claims, rank = budget.claims(), 0
    shown = []
    for claim in claims:
        ranked_claim = claim.kind.value != "TRADE"
        rank += ranked_claim
        shown.append(_view(claim, rank if ranked_claim else None))
    reserved = sum(c.reserved for c in claims)
    return BudgetView(credits=credits, reserved=reserved, free=None if credits is None else credits - reserved,
                      working_cash=budget.working_cash, claims=shown)


def _view(c: Claim, rank: int | None) -> ClaimView:
    return ClaimView(rank=rank, key=c.key, kind=c.kind.value, owner=c.owner, need=c.need, reserved=c.reserved,
                     keep=c.keep, score=c.score, reason=c.reason, waiting=c.waiting)


def waiting_claims(view: BudgetView) -> list[ClaimView]:
    """The claims held back for cash (the attention items)."""
    return [c for c in view.claims if c.waiting is not None]
