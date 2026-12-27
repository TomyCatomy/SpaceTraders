"""The fleet views: every ship with its state (idle, working, incoming, held), who works it and where it is."""
from collections.abc import Callable
from typing import Any

from actors.dispatcher.policy import DispatcherState
from actors.dispatcher.ship_states import Holder, ship_state
from actors.jobs import ShipInfo
from actors.operations import FINISHED, actor_view, members_of, operation_kind
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor


class _FleetViews:
    """Dispatcher layer: `fleet_ships()` and `fleet_ship(symbol)` (DispatcherControl). The state is derived on every
    read from the dispatcher's last scan, its records and the lease table (`ship_state`), so nothing is stored and the
    dispatcher stays as cheap as before. Needs `_supervisor`, `_dispatcher_state`."""
    _supervisor: Supervisor
    _dispatcher_state: Callable[[], DispatcherState]

    def scan_state(self) -> DispatcherState:
        """The dispatcher's state as of its last step: the last scan's ships, refused targets, policy. Read only."""
        return self._dispatcher_state()

    def observation(self) -> dict[str, Any]:
        """What a front end's look takes from the dispatcher and the supervisor, all from one moment (no await)."""
        d = self._dispatcher_state()
        leases = self._supervisor.leases.snapshot()
        history = self.operations(finished=True)  # once: the running ones are among them
        return {"scanned_at": d.scanned_at, "ships": list(d.ships.values()), "policy": d.policy.model_dump(mode="json"),
                "refused": d.refused, "held": list(d.held), "leased": [s for s in d.ships if leases.get(ship_lease(s))],
                "incoming": len(self.fleet_ships(state="incoming")),
                "actors": [actor_view(s) for s in self._supervisor.running() if s.parent_id is None],
                "operations": [o for o in history if o["status"] not in FINISHED], "history": history}

    def running_states(self) -> list[Any]:
        """The live states of the running top-level actors. Read only (on the event loop)."""
        return [s for s in self._supervisor.running() if s.parent_id is None]

    def fleet_ships(self, state: str | None = None, operation: str | None = None,
                    system: str | None = None) -> list[dict[str, Any]]:
        """Every ship of the last scan by symbol; filters: `state`, `operation` (also a lent ship's home), `system`."""
        d = self._dispatcher_state()
        views = self._ship_views(d, [d.ships[s] for s in sorted(d.ships)])
        return [v for v in views if (state is None or v["state"] == state)
                and (operation is None or operation in (v["operation_id"], v["home_operation_id"]))
                and (system is None or v["location"]["system"] == system)]

    def fleet_ship(self, symbol: str) -> dict[str, Any] | None:
        d = self._dispatcher_state()
        info = d.ships.get(symbol)
        return self._ship_views(d, [info])[0] if info is not None else None

    def _ship_views(self, d: DispatcherState, ships: list[ShipInfo]) -> list[dict[str, Any]]:
        now, leases = self._supervisor.ctx.clock.now(), self._supervisor.leases.snapshot()
        members: dict[str, dict[str, Any]] = {}  # operation id -> its members by ship
        return [_view(info, ship_state(d, info.symbol, self._holder(info.symbol, leases, members), now))
                for info in ships]

    def _holder(self, symbol: str, leases: dict[str, list[str]], members: dict[str, dict[str, Any]]) -> Holder | None:
        ids = leases.get(ship_lease(symbol))
        top = self._top(ids[0]) if ids else None
        if top is None:
            return None
        if top.actor_id not in members:
            members[top.actor_id] = {m.ship: m for m in members_of(top)}
        member = members[top.actor_id].get(symbol)
        return Holder(top.actor_id, operation_kind(top), member.role if member else None,
                      member.site if member else None)

    def _top(self, actor_id: str) -> BaseState | None:
        state = self._supervisor.get(actor_id)
        while state is not None and state.parent_id is not None:
            state = self._supervisor.get(state.parent_id)
        return state


def _view(info: ShipInfo, derived: dict[str, Any]) -> dict[str, Any]:
    state, eligible_at = derived.pop("state"), derived.pop("eligible_at")
    return {"symbol": info.symbol, "state": state, **derived, "registration_role": info.role, "frame": info.frame,
            "mounts": list(info.mounts),
            "eligible_at": eligible_at,
            "location": {"system": info.system, "waypoint": info.waypoint},
            "nav": {"status": info.nav_status, "arrival": info.arrival.isoformat() if info.arrival else None},
            "fuel": {"current": info.fuel, "capacity": info.fuel_capacity},
            "cargo": {"units": info.cargo_units, "capacity": info.cargo_capacity},
            "actions": _actions(info.symbol, state, derived)}


def _actions(symbol: str, state: str, derived: dict[str, Any]) -> list[dict[str, Any]]:
    """The requests that make sense for the ship now (hold an idle one, release a held one that nothing is changing)."""
    if state == "idle":
        return [_request("hold it", "hold", symbol)]
    if state == "held":
        return [_request("release it", "release", symbol)]
    return []


def _request(label: str, verb: str, symbol: str) -> dict[str, Any]:
    return {"label": label, "method": "POST", "path": f"/fleet/ships/{verb}", "body": {"ships": [symbol]}}

