"""What the book does beside asking and paying: further budgets (specs.py) and cancelled funding requests."""
from sqlalchemy import delete
from sqlalchemy.orm import Session

from runtime.budget import ranking
from runtime.budget.ranking import Claim
from runtime.budget.specs import BudgetSpec
from runtime.budget.table import ClaimRow
from runtime.budget.waterfall import available_with

CANCELLED = "cancelled"


class BudgetExtras:
    def _init_extras(self) -> None:
        self.specs: dict[str, BudgetSpec] = {}  # the budgets beside the default one; defined again after a restart
        self.cancelled: set[str] = set()  # keys that get no money any more (until a restart)

    def define(self, spec: BudgetSpec) -> None:
        """Add a budget beside the default one, or replace it."""
        self.specs[spec.name] = spec

    def remove(self, name: str) -> None:
        self.specs.pop(name, None)

    def cancel(self, key: str) -> bool:
        """Give back what request `key` holds and refuse it from now on: its asker is told `cancelled` (a ship order
        then ends, a buyer of goods waits until it is stopped). False: there is no such request."""
        with Session(self.engine) as session, session.begin():
            found = session.execute(delete(ClaimRow).where(ClaimRow.key == key)).rowcount > 0
        if found:
            self.cancelled.add(key)
        return found

    def _available(self, claims: list[Claim], me: Claim, credits: int) -> int:
        if not self.specs:
            return ranking.available(claims, me, credits, self.working_cash)
        return available_with(list(self.specs.values()), claims, me, credits, self.working_cash)
