"""A budget's own money over time (pure): an allowance refilled every `refill_seconds`, and one-time cash drops.

A budget with a period holds `balance`, what is left of this period's `target`: it is topped up to the target (never
above, nothing piles up) every `refill_seconds`, counted from when the period was first set. Without one (0, the
default) the target is refilled at once: there is no balance. `drop` is cash given once, on top of either, so the
budget may hold more than its target; it stays until spent.
"""
from datetime import datetime, timedelta

from runtime.budget.specs import BudgetSpec


def refilled(spec: BudgetSpec, now: datetime) -> BudgetSpec:
    """`spec` as it stands at `now`."""
    if not spec.refill_seconds:
        return spec if spec.balance is None and spec.refilled_at is None else spec.model_copy(
            update={"balance": None, "refilled_at": None})
    balance, at = spec.balance, spec.refilled_at
    period = timedelta(seconds=spec.refill_seconds)
    if balance is None or at is None:
        balance, at = spec.target, now
    elif now - at >= period:
        balance, at = spec.target, at + (now - at) // period * period
    balance = min(balance, spec.target)
    if (balance, at) == (spec.balance, spec.refilled_at):
        return spec
    return spec.model_copy(update={"balance": balance, "refilled_at": at})


def carried(spec: BudgetSpec, old: BudgetSpec | None) -> BudgetSpec:
    """A redefined budget keeps what it had: the balance, the period and the drops are the book's, not the caller's."""
    if old is None:
        return spec
    kept = {name: getattr(old, name) for name in ("balance", "refilled_at", "drop", "drop_id", "dropped_at")}
    return spec.model_copy(update=kept)


def paid(spec: BudgetSpec, amount: int) -> BudgetSpec:
    """`spec` once `amount` left the account. With a period the allowance goes first (it would be topped up anyway),
    then the drop; without one the allowance is back at once, so it is the drop that is used up."""
    base = 0 if spec.balance is None else min(spec.balance, amount)
    changes = {"drop": spec.drop - min(spec.drop, amount - base)}
    if spec.balance is not None:
        changes["balance"] = spec.balance - base
    return spec.model_copy(update=changes)
