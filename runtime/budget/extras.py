"""What the book does beside asking and paying: further budgets (specs.py) and cancelled funding requests."""
from sqlalchemy import delete
from sqlalchemy.orm import Session

from runtime.budget import ranking
from runtime.budget.kinds import ClaimKind
from runtime.budget.ranking import Claim
from runtime.budget.refill import carried, paid, refilled
from runtime.budget.specs import MAIN, BudgetSpec, chain
from runtime.budget.stored import delete_spec, load_specs, save_spec
from runtime.budget.table import ClaimRow
from runtime.budget.waterfall import available_with

CANCELLED = "cancelled"


class BudgetExtras:
    def _init_extras(self) -> None:
        self.specs: dict[str, BudgetSpec] = load_specs(self.engine)  # the budgets beside the default one (stored)
        self.cancelled: set[str] = set()  # keys that get no money any more (until a restart)

    def define(self, spec: BudgetSpec) -> BudgetSpec:
        """Add a budget beside the default one, or replace it (stored: it is there again after a restart). What it has
        left of its allowance and drops stays (refill.py)."""
        old = self.specs.get(spec.name)
        spec = refilled(carried(spec, old), self.clock.now())
        if old != spec:
            save_spec(self.engine, spec)
            self.specs = {**self.specs, spec.name: spec}  # replaced, never mutated: readers iterate it
        return spec

    def listed(self) -> list[BudgetSpec]:
        """The budgets as they stand now, refills applied."""
        now = self.clock.now()
        return [refilled(s, now) for s in self.specs.values()]

    def drop(self, name: str, amount: int, drop_id: str) -> BudgetSpec | None:
        """Give budget `name` `amount` once, on top of its target; `drop_id` seen last: nothing. None: no budget."""
        if name not in self.specs:
            return None
        now = self.clock.now()
        spec = refilled(self.specs[name], now)
        if spec.drop_id != drop_id:
            spec = spec.model_copy(update={"drop": spec.drop + amount, "drop_id": drop_id, "dropped_at": now})
            save_spec(self.engine, spec)
            self.specs = {**self.specs, name: spec}
        return spec

    def _paid_from(self, key: str, kind: ClaimKind, amount: int) -> BudgetSpec | None:
        """The budget with money of its own (a period, a drop) that request `key`'s payment comes out of, as it is
        after it; None: its first budget is the default one, or has none."""
        name = chain(list(self.specs.values()), kind, key)[0]
        if name == MAIN:
            return None
        spec = refilled(self.specs[name], self.clock.now())
        if spec.route(kind, key) is None or (spec.balance is None and not spec.drop):
            return None
        return paid(spec, amount)

    def remove(self, name: str) -> bool:
        """Drop budget `name`: what it held is the default budget's again. False: there is no such budget."""
        if name not in self.specs:
            return False
        delete_spec(self.engine, name)
        self.specs = {n: s for n, s in self.specs.items() if n != name}
        return True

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
            return ranking.available(claims, me, credits)
        return available_with(self.listed(), claims, me, credits)
