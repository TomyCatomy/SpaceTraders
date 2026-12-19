"""GET /budget: the credits, what is reserved, and the claims in rank order."""
from fastapi import APIRouter

from hq.deps import Services
from hq.errors import HQError
from hq.overview import credits_of
from runtime.budget import BudgetView, budget_view

router = APIRouter(tags=["budget"])


@router.get("/budget", response_model=BudgetView)
def get_budget(hq: Services) -> BudgetView:
    """The agent's credits, what claims hold reserved, the free credits, and every claim in rank order (contract
    goods, then ship purchases by expected payback per credit, then the gate; trade rounds' working cash last, not
    ranked): its need, its reservation, and `waiting`, why it holds less than it asked for (docs/design/budget.md)."""
    if hq.budget is None:
        raise HQError(503, "no budget is wired into this process", "budget_unavailable")
    return budget_view(hq.budget, credits_of(hq))
