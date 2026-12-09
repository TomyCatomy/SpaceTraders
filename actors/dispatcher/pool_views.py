"""What a manual allocation needs to see: each pool, what its ships are doing, and which other ships could join."""
from collections.abc import Callable
from typing import Any

from actors.cyclical import CyclicalState
from actors.dispatcher.policy import DispatcherState
from actors.jobs import ShipInfo
from actors.multi_ship import CyclicalMultiShipState, MultiShipState
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor


class _PoolViews:
    """Dispatcher layer: `pools()` and `pool(actor_id)` (DispatcherControl)."""
    _supervisor: Supervisor
    _dispatcher_state: Callable[[], DispatcherState]

    def pools(self) -> list[dict[str, Any]]:
        return [self._pool_view(s) for s in self._supervisor.running() if isinstance(s, MultiShipState)]

    def pool(self, actor_id: str) -> dict[str, Any] | None:
        state = self._supervisor.get(actor_id)
        return self._pool_view(state) if isinstance(state, MultiShipState) else None

    def _pool_view(self, s: MultiShipState) -> dict[str, Any]:
        dispatcher = self._dispatcher_state()
        leases = self._supervisor.leases.snapshot()
        outside = [info for symbol, info in sorted(dispatcher.ships.items()) if symbol not in s.ships]
        return {**_header(s),
                "ships": [self._member(s, ship, dispatcher.ships.get(ship)) for ship in s.ships],
                "releasing": [{"copy_actor_id": copy, "allow_finish_task": allow} for copy, allow in s.dropped.items()],
                "candidates": [_candidate(s, dispatcher, leases, info) for info in outside]}

    def _member(self, s: MultiShipState, ship: str, info: ShipInfo | None) -> dict[str, Any]:
        copy_id = s.running.get(ship)
        copy = self._supervisor.get(copy_id) if copy_id else None
        return {"ship": ship, "copy_actor_id": copy_id, "copy": _copy_view(copy) if copy else None,
                "outcome": s.outcomes.get(ship), "location": _location(info)}


def _header(s: MultiShipState) -> dict[str, Any]:
    return {"actor_id": s.actor_id, "kind": s.kind, "status": s.status.value, "phase": str(s.phase),
            "paused": s.paused, "cyclical": isinstance(s, CyclicalMultiShipState), "template_kind": s.template.kind,
            "template": s.template.model_dump(mode="json"), "prerequisites": s.prerequisites.model_dump(mode="json"),
            "completed": s.completed, "last_error": s.last_error, "lent": list(s.lent),
            "reruns": {ship: at.isoformat() for ship, at in s.reruns.items()}}


def _copy_view(copy: BaseState) -> dict[str, Any]:
    leaf = copy.active_path()[-1]
    return {"kind": copy.kind, "phase": str(copy.phase), "status": copy.status.value, "paused": copy.paused,
            "summary": " > ".join(f"{node.kind}:{node.phase}" for node in copy.active_path()),
            "in_task": copy.in_task() if isinstance(copy, CyclicalState) else None,
            "busy_until": leaf.busy_until.isoformat() if leaf.busy_until else None,
            "failures": leaf.failures, "last_error": leaf.last_error}


def _candidate(s: MultiShipState, dispatcher: DispatcherState, leases: dict[str, list[str]],
               info: ShipInfo) -> dict[str, Any]:
    """A ship outside the pool: may it join now (`free` and no `problems`), and what holds it otherwise."""
    held_by = leases.get(ship_lease(info.symbol), [])
    assignment = dispatcher.assignments.get(info.symbol)
    return {"ship": info.symbol, "role": info.role, "frame": info.frame, "free": not held_by, "held_by": held_by,
            "held": info.symbol in dispatcher.held, "reserved": info.symbol in dispatcher.policy.reserved,
            "job": assignment.job if assignment else None, "problems": s.prerequisites.problems(info),
            "location": _location(info)}


def _location(info: ShipInfo | None) -> dict[str, Any] | None:
    if info is None:
        return None
    return {"system": info.system, "waypoint": info.waypoint, "nav_status": info.nav_status,
            "arrival": info.arrival.isoformat() if info.arrival else None,
            "cargo": f"{info.cargo_units}/{info.cargo_capacity}", "fuel": f"{info.fuel}/{info.fuel_capacity}"}


def _ship_entry(state: DispatcherState, holders: dict[str, list[str]], symbol: str, ship: ShipInfo) -> dict[str, Any]:
    assignment = state.assignments.get(symbol)
    retry_after = state.retry_after.get(symbol)
    return {**ship.model_dump(mode="json"), "held_by": holders.get(ship_lease(symbol), []),
            "assignment": assignment.model_dump(mode="json") if assignment else None,
            "reserved": symbol in state.policy.reserved, "held": symbol in state.held,
            "job_failures": state.job_failures.get(symbol, 0),
            "retry_after": retry_after.isoformat() if retry_after is not None else None,
            "last_outcome": state.last_outcome.get(symbol)}
