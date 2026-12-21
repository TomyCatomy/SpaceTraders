"""The stalled view: stalled actors (runtime/stalled.py) and idle ships, for an operator's check-in."""
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from actors.dispatcher.policy import DispatcherState
from actors.jobs import ShipInfo
from runtime.leases import ship_lease
from runtime.stalled import parked_actors, stalled_actors
from runtime.supervisor import Supervisor


class _StalledViews:
    """Dispatcher layer: `stalled(minutes)` (DispatcherControl). Needs `_supervisor` and `_dispatcher_state`."""
    _supervisor: Supervisor
    _dispatcher_state: Callable[[], DispatcherState]

    def stalled(self, minutes: float) -> dict[str, Any]:
        """Stalled actors, and ships of the last scan no actor has held for `minutes` (held from the dispatcher or
        not). How long a ship has been free is known since this process started (`LeaseTable.free_since`)."""
        now, minimum = self._supervisor.ctx.clock.now(), timedelta(minutes=minutes)
        state = self._dispatcher_state()
        ships = [_idle_ship(state, info, since, now) for info in state.ships.values()
                 if (since := self._supervisor.leases.free_since(ship_lease(info.symbol))) is not None
                 and now - since >= minimum]
        running = self._supervisor.running()
        return {"minutes": minutes, "actors": stalled_actors(running, now, minimum), "parked": parked_actors(running),
                "ships": sorted(ships, key=lambda s: s["since"])}


def _idle_ship(state: DispatcherState, info: ShipInfo, since: datetime, now: datetime) -> dict[str, Any]:
    return {"ship": info.symbol, "role": info.role, "since": since.isoformat(), "held": info.symbol in state.held,
            "reason": _why_idle(state, info.symbol, now), "location": _location(info)}


def _why_idle(state: DispatcherState, ship: str, now: datetime) -> str:
    retry_after = state.retry_after.get(ship)
    if ship in state.handovers:
        return "being handed over"
    if ship in state.held:
        return "held from automation (POST /fleet/ships/hold) with no actor"
    if retry_after is not None and retry_after > now:
        return f"backing off until {retry_after.isoformat()}: {state.last_outcome.get(ship)}"
    return f"no job for it in the policy (last: {state.last_outcome.get(ship) or 'none'})"


def _location(info: ShipInfo) -> dict[str, Any]:
    return {"system": info.system, "waypoint": info.waypoint, "nav_status": info.nav_status,
            "arrival": info.arrival.isoformat() if info.arrival else None,
            "cargo": f"{info.cargo_units}/{info.cargo_capacity}", "fuel": f"{info.fuel}/{info.fuel_capacity}"}
