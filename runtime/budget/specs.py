"""Additional budgets beside the default one: a target, routing rules, ranks, and whether goods aboard count."""
from datetime import datetime

from pydantic import BaseModel, Field

from runtime.budget.kinds import ClaimKind

MAIN = "main"  # the default budget: what no other budget holds, ranked as in ranking.py


class Route(BaseModel):
    """Which funding requests go to a budget, and how they are treated there."""
    kind: ClaimKind
    key_prefix: str = ""  # only claims whose key starts with it
    boost: float = Field(default=1.0, gt=0)  # the claim's score counts this many times in the budget's queue
    main_first: bool = False  # ask the default budget first, this one only for what that does not cover
    jumps: bool = False  # when coming from another budget, go ahead of this budget's queue instead of behind it
    compounds: bool = False  # a claim ahead that cannot be paid in full does not hold this one back


class BudgetSpec(BaseModel):
    name: str
    target: int = Field(ge=0)  # credits this budget should hold
    routes: list[Route] = []
    priority: int = 1  # higher beats lower when a request fits several; the default budget is 0
    funding: int = 1  # higher is filled first when the cash does not fill every target
    cargo_kinds: list[str] = []  # opt in: goods aboard that these actors' kinds bought count towards the target
    profit_cargo_kinds: list[str] = []  # ... and these, load by load, only where their destination pays more
    held: int = 0  # the value of the goods counted (cargo.py)
    refill_seconds: float = Field(default=0, ge=0)  # the target is topped up this often (0: at once), see refill.py
    balance: int | None = None  # what is left of this period's target (None: no period)
    refilled_at: datetime | None = None  # when this period began
    drop: int = 0  # one-time cash not yet spent, on top of the target
    drop_id: str | None = None  # the latest drop, so sending it again adds nothing
    dropped_at: datetime | None = None

    @property
    def cash_target(self) -> int:
        allowance = self.target if self.balance is None else self.balance
        return max(0, allowance + self.drop - self.held)

    def route(self, kind: ClaimKind, key: str) -> Route | None:
        return next((r for r in self.routes if r.kind is kind and key.startswith(r.key_prefix)), None)


def chain(specs: list[BudgetSpec], kind: ClaimKind, key: str) -> list[str]:
    """The budgets a request may draw from, first choice first. A JUMP ends with every other budget that money is
    spent from (it has routes): savings never hold a ship at its gate. A budget with no routes is kept back."""
    fits = sorted(((s, r) for s in specs if (r := s.route(kind, key))), key=lambda p: -p[0].priority)
    above = [s.name for s, r in fits if s.priority >= 0 and not r.main_first]
    order = above + [MAIN] + [s.name for s, _ in fits if s.name not in above]
    if kind is ClaimKind.JUMP:  # borrowing from what is filled last first
        order += [s.name for s in sorted(specs, key=lambda s: (s.funding, s.name)) if s.routes and s.name not in order]
    return order
