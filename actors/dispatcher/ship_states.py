"""The ship state of one ship: idle, working, incoming or held (pure; design: docs/design/operations.md, 4)."""
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from actors.dispatcher.policy import DispatcherState, Handover
from runtime.state import HandActor, HandJob

STATES = ("idle", "working", "incoming", "held")


@dataclass(frozen=True)
class Holder:
    """The operation whose lease holds a ship, and what the ship is there (from the operation's members)."""
    operation_id: str
    kind: str | None = None
    role: str | None = None
    site: str | None = None


def ship_state(d: DispatcherState, symbol: str, holder: Holder | None, now: datetime) -> dict[str, Any]:
    """
    The state of `symbol`, in the order of the design (4.2): a handover record -> `incoming` (the record also puts the
    ship into `held`, so it is checked first); a lease holder -> `working`; a loan whose borrower has not leased the
    ship yet -> `working` for the borrower; `held`; else `idle`. `replacement` (an `assign_job` with `replace` under
    way) is set whatever the state: the ship is `working` for the actor being cancelled, then `held` until the job
    starts. Computed on read from the dispatcher's state and the lease table, never stored.
    """
    loan = d.loans.get(symbol)
    out: dict[str, Any] = {"state": "idle", "operation_id": None, "operation_kind": None, "role": None, "site": None,
                           "home_operation_id": loan.pool if loan else None, "lent": loan is not None,
                           "incoming": None, "replacement": _replacement(d, symbol), "held_reason": None,
                           "eligible_at": None, "job_failures": d.job_failures.get(symbol, 0),
                           "last_outcome": d.last_outcome.get(symbol)}
    if symbol in d.handovers:
        return {**out, "state": "incoming", **_incoming(d.handovers[symbol])}
    if holder is not None:
        return {**out, "state": "working", "operation_id": holder.operation_id, "operation_kind": holder.kind,
                "role": holder.role, "site": holder.site}
    if loan is not None:  # lent out, the borrower has not leased it yet
        return {**out, "state": "working", "operation_id": loan.borrower, "role": "borrowed"}
    if symbol in d.held or symbol in d.policy.reserved or d.policy.holds(d.ships.get(symbol)):
        return {**out, "state": "held", "held_reason": _held_reason(d, symbol)}
    retry = d.retry_after.get(symbol)
    return {**out, "eligible_at": retry.isoformat() if retry is not None and retry > now else None}


def _incoming(record: Handover) -> dict[str, Any]:
    then, handed = record.then, record.handed
    job = handed.job or (then.job if isinstance(then, HandJob) else None)
    role = then.role if isinstance(then, HandActor) else None
    site = then.site if isinstance(then, HandActor) else None
    return {"operation_id": handed.actor_id, "role": role, "site": site,
            "incoming": {"buyer": record.buyer, "to": handed.to, "job": job, "reason": handed.reason}}


def _replacement(d: DispatcherState, symbol: str) -> dict[str, Any] | None:
    record = d.replacements.get(symbol)
    return {"cancelling": record.cancel, "job": record.job} if record is not None else None


def _held_reason(d: DispatcherState, symbol: str) -> str:
    """Why it is held, as far as the dispatcher's state tells (a hold rule or the legacy `reserved`)."""
    if symbol in d.replacements:
        return f"replacing {d.replacements[symbol].cancel} with job {d.replacements[symbol].job}"
    if symbol in d.policy.reserved and symbol not in d.held:
        return "reserved"
    if symbol not in d.held and d.policy.holds(d.ships.get(symbol)):
        return "hold rule"
    if "CANCELLED" in (d.last_outcome.get(symbol) or ""):
        return "stopped"
    return "operator"
