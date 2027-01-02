"""
The budget: one owner of the agent's credits (design: `docs/design/budget.md`).

- `kinds.py`: `ClaimKind` and the numbers (LAPSE, the default rate); `tag.py`: `BudgetTag`, how a buyer is told to ask.
- `ranking.py`: the pure rules (rank, what a claim may reserve, why it waits).
- `specs.py` + `waterfall.py` + `cargo.py`: budgets beside the default one (`Budget.define`): target, routing rules,
  priority, funding order, goods aboard counting towards the target.
- `refill.py`: an allowance refilled every so often, and one-time cash drops.
- `extras.py` + `stored.py`: those budgets on the book (persisted), and cancelling a funding request.
- `table.py` + `book.py`: `Budget` (persistent claims, `ask` / `spent` / `release` / `sweep`), `Grant`.
- `scoring.py`: a ship purchase's score (expected net per hour per credit, measured where possible).
- `view.py`: `budget_view`, for HQ `GET /budget` and the attention items.

`StepContext.budget` is None when no budget is wired (tests, scripts): spenders then keep their own local floors.
"""
from runtime.budget.book import Budget, Grant
from runtime.budget.cargo import cargo_value, unit_price
from runtime.budget.kinds import DEFAULT_RATE_PER_HOUR, LAPSE, ClaimKind
from runtime.budget.ranking import Claim, ranked
from runtime.budget.scoring import ship_score
from runtime.budget.specs import MAIN, BudgetSpec, Route
from runtime.budget.tag import BudgetTag
from runtime.budget.view import BudgetView, budget_view, waiting_claims

__all__ = [
    "MAIN", "BudgetSpec", "Route", "cargo_value", "unit_price",
    "Budget", "BudgetTag", "BudgetView", "Claim", "ClaimKind",
    "DEFAULT_RATE_PER_HOUR", "Grant", "LAPSE", "budget_view", "ranked", "ship_score", "waiting_claims",
]
