"""Checking a request to start a pool, and the lease change of a pool."""
from collections.abc import Iterable, Mapping

from actors.jobs import ShipInfo
from actors.multi_ship.errors import AllocationError, NotAPool, ShipLeased
from actors.multi_ship.members import _check_actor, _check_inits, _drop, _ids, removal_order
from actors.multi_ship.prerequisites import ShipPrerequisites
from actors.multi_ship.state import MultiShipState
from runtime.leases import LeaseConflict
from runtime.state import BaseState, RoleSpec
from runtime.state.protocol import check_fleet
from runtime.supervisor import Supervisor

__all__ = ["_check_fleet", "_check_start", "_drop", "_ids", "_lease", "_pool", "removal_order"]


def _check_start(state: MultiShipState, ships: str | Iterable[str], inits: Mapping[str, BaseState] | None) -> list[str]:
    """Checks a new pool's template, ships and inits; returns the ship ids."""
    template = state.template
    if "ship" not in type(template).model_fields:
        raise AllocationError(f"template {template.kind} has no `ship` field")
    _check_actor(template)
    ids = _ids(ships)
    if not ids:
        raise AllocationError("a multi-ship actor needs at least one ship (it ends once every copy has ended)")
    _check_inits(ids, inits)
    return ids


def _check_fleet(fleet: Mapping[str, ShipInfo], ids: list[str], prerequisites: ShipPrerequisites) -> None:
    """Every ship is in the fleet (as the caller knows it) and meets the pool's prerequisites."""
    check_fleet(fleet, ids, RoleSpec(prerequisites=prerequisites))


def _pool(state: BaseState) -> MultiShipState:
    if not isinstance(state, MultiShipState):
        raise NotAPool(f"actor {state.actor_id} is a {state.kind}, not a multi-ship actor")
    if state.finished:
        raise NotAPool(f"actor {state.actor_id} has finished ({state.status})")
    return state


def _lease(supervisor: Supervisor, s: MultiShipState, claims: set[str]) -> None:
    try:
        supervisor.leases.lease(s.actor_id, s.parent_id, claims)
    except LeaseConflict as error:
        raise ShipLeased(str(error)) from error
