"""Describing a top-level actor as an operation: status, members, title and params (pure; no kind is imported)."""
from typing import Any

from actors.operations.kinds import POOL_KINDS, kind_info, operation_kind
from actors.operations.record import Member, OperationStatus
from runtime.leases import SHIP_PREFIX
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
    """The ships the operation works with, by role (kind-specific for the coordinated kinds, else its ship leases)."""
    kind = operation_kind(state)
    if state.kind in POOL_KINDS:
        role = next(iter(kind_info(kind).roles), "ship")
        return [Member(ship=s, role=role) for s in state.ships] + [Member(ship=s, role=role, lent=True)
                                                                  for s in state.lent]
    by_actor = {"extraction": _extraction, "contract_plan": _contract, "build_gate": _gate, "explore": _explore}
    found = by_actor[state.kind](state) if state.kind in by_actor else _from_claims(state)
    return list({(m.ship, m.role): m for m in found}.values())


def _extraction(s: BaseState) -> list[Member]:
    members = [Member(ship=t, role="transport", lent=t in s.borrowed) for t in s.transports]
    for site in s.sites:
        w = site.waypoint
        members += [Member(ship=x, role="extractor", site=w) for x in site.extractors]
        singles = (("store", site.store), ("surveyor", site.surveyor))
        members += [Member(ship=x, role=role, site=w) for role, x in singles if x]
        members += [Member(ship=x, role="retiring", site=w) for x in site.retiring]
    return members


def _contract(s: BaseState) -> list[Member]:
    roles = [("buyer", s.buyers), ("miner", s.miners), ("hauler", s.haulers)]
    return [Member(ship=s.ship, role="command")] + [Member(ship=x, role=r, lent=x in s.borrowed)
                                                     for r, ships in roles for x in ships]


def _gate(s: BaseState) -> list[Member]:
    return [Member(ship=x, role="buyer", lent=x in s.borrowed) for x in s.all_ships()]


def _explore(s: BaseState) -> list[Member]:
    ships = [*s.probes, *(p.ship for p in s.fleet.values() if p.ship not in s.probes)]
    return [Member(ship=x, role="probe") for x in ships]


def _from_claims(state: BaseState) -> list[Member]:
    role = next(iter(kind_info(operation_kind(state)).roles), "ship")
    ships = sorted(c.removeprefix(SHIP_PREFIX) for c in state.tree_claims() if c.startswith(SHIP_PREFIX))
    return [Member(ship=ship, role=role) for ship in ships]


def params_of(state: BaseState) -> dict[str, Any]:
    """The state's own settings that are plain values (a pool's: its template's); sites for an extraction."""
    node = state.template if state.kind in POOL_KINDS else state
    params = {name: value for name in type(node).model_fields if name not in _BASE_FIELDS
              and _plain(value := getattr(node, name))}
    if state.kind == "extraction":
        params["sites"] = [{"waypoint": s.waypoint, "mode": s.mode, "sale": s.sale} for s in state.sites]
    return params


def _plain(value: Any) -> bool:
    if isinstance(value, list):
        return len(value) <= 20 and all(isinstance(v, str) for v in value)
    return value is None or isinstance(value, (str, int, float, bool))


def title_of(state: BaseState, members: list[Member]) -> str:
    """"Trade (SHIP-1)": the kind and what it is about: its waypoint or system, else its first ships."""
    kind = operation_kind(state)
    params = params_of(state)
    subject = next((str(params[k]) for k in ("waypoint", "dest", "system", "gate") if params.get(k)), None)
    if subject is None and state.kind == "extraction":
        subject = ", ".join(s["waypoint"] for s in params["sites"][:2])
    if subject is None and members:
        subject = ", ".join(m.ship for m in members[:2]) + (f" +{len(members) - 2}" if len(members) > 2 else "")
    return f"{kind.replace('_', ' ').capitalize()} ({subject})" if subject else kind.replace("_", " ").capitalize()
