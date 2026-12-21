"""Describing a top-level actor as an operation: status, members, title and params (pure; no kind is imported)."""
from typing import Any

from actors.operations.kinds import POOL_KINDS, operation_kind
from actors.operations.record import Member, OperationStatus
from runtime.stalled import parked_note
from runtime.state import BaseState, Status

_FINISHED = {Status.DONE: OperationStatus.DONE, Status.FAILED: OperationStatus.FAILED,
             Status.CANCELLED: OperationStatus.STOPPED}
_BASE_FIELDS = frozenset(BaseState.model_fields) | {"kind", "phase"}


def status_of(state: BaseState) -> OperationStatus:
    """The one status enum: finished ones as ended; paused; `waiting` (parked by design, or a pool whose ships all
    wait out of work); `starting` before the first step committed; else running."""
    if state.finished:
        return _FINISHED[state.status]
    if state.paused:
        return OperationStatus.PAUSED
    if waiting_note(state) is not None:
        return OperationStatus.WAITING
    return OperationStatus.STARTING if state.progress_at is None else OperationStatus.RUNNING


def waiting_note(state: BaseState) -> str | None:
    """Why a running operation is idle by design, or None."""
    if state.kind in POOL_KINDS and state.ships and all(ship in state.reruns for ship in state.ships):
        return "no ship has work (no paying route); retrying later"
    return parked_note(state)


def outcome_reason(state: BaseState) -> str | None:
    return state.last_error or (getattr(state, "reason", None) if isinstance(getattr(state, "reason", None), str)
                                else None)


def members_of(state: BaseState) -> list[Member]:
    """The ships the operation works with, by role: its members protocol (`BaseState.members`), one per ship+role."""
    return list({(m.ship, m.role): m for m in state.members()}.values())


def params_of(state: BaseState) -> dict[str, Any]:
    """The state's own settings that are plain values (a pool's: its template's); sites for an extraction."""
    node = state.template if state.kind in POOL_KINDS else state
    params = {name: value for name in type(node).model_fields if name not in _BASE_FIELDS
              and _plain(value := getattr(node, name))}
    if hasattr(node, "live_counts"):  # counters that include what unfinished batches did so far
        params.update(node.live_counts())
    if state.kind == "extraction":
        params["sites"] = [site_params(s) for s in state.sites]
        params["diversions"] = [d.model_dump(mode="json") for d in state.diversions]
    if state.kind in ("contract_plan", "supply_plan") and state.sourcing is not None:
        params["sourcing"] = state.sourcing.model_dump(mode="json")  # which operations carry what, and why
    if state.kind == "supply_plan":
        params["lots"] = [lot.model_dump(mode="json") for lot in state.sale_lots()[-20:]]  # what each sale got
    return params


def site_params(site: Any) -> dict[str, Any]:
    """A site as the start asked for it (mode and sale as chosen), with the optional settings that are set."""
    out = {"waypoint": site.waypoint, "mode": site.mode, "sale": site.sale, "drift": site.drift}
    optional = {"prefer_goods": site.prefer_goods, "goods": site.goods, "backup": site.backup,
                "min_value": site.min_value}
    return {**out, **{k: v for k, v in optional.items() if v not in (None, [], {})}}


def _plain(value: Any) -> bool:
    if isinstance(value, list):
        return len(value) <= 20 and all(isinstance(v, str) for v in value)
    return value is None or isinstance(value, (str, int, float, bool))


def title_of(state: BaseState, members: list[Member]) -> str:
    """"Trade (SHIP-1)": the kind and what it is about: its waypoint or system, else its first ships."""
    kind = operation_kind(state)
    params = params_of(state)
    subject = next((str(params[k]) for k in ("waypoint", "dest", "market", "system", "gate") if params.get(k)), None)
    if subject is None and state.kind == "extraction":
        subject = ", ".join(s["waypoint"] for s in params["sites"][:2])
    if subject is None and members:
        subject = ", ".join(m.ship for m in members[:2]) + (f" +{len(members) - 2}" if len(members) > 2 else "")
    return f"{kind.replace('_', ' ').capitalize()} ({subject})" if subject else kind.replace("_", " ").capitalize()
