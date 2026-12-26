"""`BudgetTag`: how a buyer (BuyGood) is told to ask the budget, carried by the states that build it."""
from pydantic import BaseModel

from runtime.budget.kinds import ClaimKind


class BudgetTag(BaseModel):
    """The claims of a buyer are `{kind}:{ref}:{its actor id}`: `ref` names what it buys for (a contract id, the gate
    site),"""
    kind: ClaimKind
    ref: str
    score: float | None = None  # expected return on the money, ranking it in a budget (waterfall.py)
    reason: str = ""

    def key(self, actor_id: str) -> str:
        return f"{self.kind.value.lower()}:{self.ref}:{actor_id}"
