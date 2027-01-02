"""The budget routes: the credits, what is reserved, the claims in rank order, and cancelling one."""
from fastapi import APIRouter

from hq.deps import Services
from hq.errors import HQError
from hq.overview import credits_of
from runtime.budget import BudgetView, budget_view

router = APIRouter(tags=["budget"])


@router.get("/budget", response_model=BudgetView)
async def get_budget(hq: Services) -> BudgetView:
    """The agent's credits, what claims hold reserved, the free credits, and every claim in rank order (contract
    goods, then ship purchases by expected payback per credit, then the gate; trade rounds' working cash last, not
    ranked): its need, its reservation, and `waiting`, why it holds less than it asked for (docs/design/budget.md)."""
    if hq.budget is None:
        raise HQError(503, "no budget is wired into this process", "budget_unavailable")
    return budget_view(hq.budget, credits_of(hq))


@router.delete("/budget/claims/{key:path}", response_model=BudgetView)
async def cancel_claim(hq: Services, key: str) -> BudgetView:
    """Cancel the funding request `key` (as GET /budget lists it): it gives back what it holds and gets nothing more
    until a restart. A ship order then ends; a buyer of contract or gate goods waits until its operation is stopped.
    Whoever wants it again must order anew. 404 `no_claim`."""
    if hq.budget is None:
        raise HQError(503, "no budget is wired into this process", "budget_unavailable")
    if not hq.budget.cancel(key):
        raise HQError(404, f"there is no funding request {key!r}", "no_claim")
    return budget_view(hq.budget, credits_of(hq))
