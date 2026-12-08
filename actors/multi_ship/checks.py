"""Checking a control request and applying it to a pool's state."""
from collections.abc import Iterable, Mapping

from actors.jobs import ShipInfo
from actors.multi_ship.errors import AllocationError, NotAPool, PrerequisitesNotMet, ShipLeased, UnknownShip
from actors.multi_ship.state import MultiShipState, ShipPrerequisites
from runtime.actor import actor_for
from runtime.leases import LeaseConflict
from runtime.state import BaseState
from runtime.supervisor import Supervisor


def _ids(ships: str | Iterable[str]) -> list[str]:
    ids = [ships] if isinstance(ships, str) else list(ships)
    duplicates = sorted({ship for ship in ids if ids.count(ship) > 1})
    if duplicates:
        raise AllocationError(f"ships given more than once: {duplicates}")
    return ids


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
    unknown = [ship for ship in ids if ship not in fleet]
    if unknown:
        raise UnknownShip(f"no such ship(s): {unknown}")
    unfit = {ship: problems for ship in ids if (problems := prerequisites.problems(fleet[ship]))}
    if unfit:
        raise PrerequisitesNotMet("; ".join(f"{ship}: {', '.join(p)}" for ship, p in unfit.items()))


def _check_inits(ids: list[str], inits: Mapping[str, BaseState] | None) -> None:
    """Per-ship init actors must be for ships of the same call and be actor states."""
    for ship, init in (inits or {}).items():
        if ship not in ids:
            raise AllocationError(f"an init for {ship}, which is not among the ships {ids}")
        if not isinstance(init, BaseState):
            raise AllocationError(f"the init for {ship} is not an actor state")
        _check_actor(init)


def _check_actor(state: BaseState) -> None:
    try:
        actor_for(state)
    except LookupError as error:
        raise AllocationError(str(error)) from error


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


def _drop(s: MultiShipState, ships: list[str], allow_finish_task: bool) -> list[str]:
    """Take `ships` out of the pool's state; returns the ids of their running copies (to release)."""
    copies = []
    for ship in ships:
        s.ships.remove(ship)
        s.forget(ship)
        copy = s.running.pop(ship, None)
        if copy is not None:
            s.dropped[copy] = allow_finish_task
            copies.append(copy)
    return copies


def removal_order(s: MultiShipState) -> list[str]:
    """Which ships `remove_ship_count` takes first: idle ones (their copy has ended), then the others, most recently
    added first within each group."""
    newest_first = list(reversed(s.ships))
    return ([ship for ship in newest_first if ship in s.outcomes]
            + [ship for ship in newest_first if ship not in s.outcomes])
