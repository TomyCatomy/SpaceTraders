"""Uniform refusals of the dispatcher: a failed `CommandResult` with `code`, `fix` and `blocked_by` filled in."""
from collections.abc import Callable
from typing import Any

from runtime.control import CommandResult, ErrorKind, Fix, code_of, failure, request
from runtime.supervisor import Supervisor

_BUSY = ("working", "incoming")


class _Refusals:
    """Dispatcher layer: `_refuse(error, command, kind)` (a command's failure) and `refuse_ships(symbols, verb)`
    (hold or release ships that cannot be). A ship in the way gets the requests that free it. Needs `fleet_ship`,
    `_supervisor`."""
    _supervisor: Supervisor
    fleet_ship: Callable[[str], dict[str, Any] | None]

    def _refuse(self, error: BaseException, command: Any, kind: ErrorKind, **fields: Any) -> CommandResult:
        fix: list[Fix] | None = None
        blocked: list[str] | None = None
        if code_of(error) == "ship_in_operation":
            ships = _ships_of(command)
            fix, blocked = self._freeing([v for s in ships if (v := self.fleet_ship(s)) and v["state"] in _BUSY])
        return failure(error, kind, fix=fix or None, blocked_by=blocked or None, **fields)

    def _refuse_cancel(self, command: Any) -> CommandResult | None:
        if getattr(command, "actor_id", None) != getattr(self, "actor_id", 0) or command.type != "cancel":
            return None
        return failure("the dispatcher cannot be cancelled; pause it or disable its policy", ErrorKind.CONFLICT,
                       code="dispatcher_not_cancellable", actor_id=command.actor_id,
                       fix=[request("pause it", "POST", f"/actors/{command.actor_id}/pause")])

    def refuse_ships(self, symbols: list[str], verb: str) -> CommandResult | None:
        """None if `verb` (hold or release) may go ahead for all `symbols`; else the refusal: 404 `unknown_ship`, or
        409 `ship_in_operation` / `ship_incoming` (a release also refuses a ship being replaced)."""
        views = [self.fleet_ship(s) for s in symbols]
        missing = [s for s, v in zip(symbols, views, strict=True) if v is None]
        if missing:
            return failure(f"no such ship(s) in the dispatcher's last scan: {missing}", ErrorKind.NOT_FOUND,
                           code="unknown_ship", ships=missing)
        blocked = [v for v in views if v["state"] in _BUSY or (verb == "release" and v["replacement"])]
        if not blocked:
            return None
        code = "ship_incoming" if any(v["state"] == "incoming" for v in blocked) else "ship_in_operation"
        fix, by = self._freeing(blocked)
        text = f"cannot {verb}: " + ", ".join(f"{v['symbol']} ({_why(v)})" for v in blocked)
        return failure(text, ErrorKind.CONFLICT, code=code, fix=fix, blocked_by=by,
                       ships=[v["symbol"] for v in blocked])

    def _freeing(self, views: list[dict[str, Any]]) -> tuple[list[Fix], list[str]]:
        """The requests that free these ships (take it out of its pool, or stop its operation), and who holds them."""
        fix = [f for v in views for f in self._ship_fix(v)]
        return fix, sorted({o for v in views if (o := v["operation_id"] or _buyer(v))})

    def _live(self, ship: dict[str, Any]) -> bool:
        """The ship's role in its operation takes members live (the operation's own members protocol says so)."""
        state = self._supervisor.get(ship["operation_id"] or "")
        spec = state.roles().get(ship["role"] or "") if state is not None else None
        return spec is not None and spec.live

    def _ship_fix(self, ship: dict[str, Any]) -> list[Fix]:
        op = ship["operation_id"]
        if ship["state"] != "working":
            return []
        out = []
        if self._live(ship) and not ship["lent"]:
            out.append(request("take it out of its operation", "POST", f"/operations/{op}/ships/remove",
                               {"ships": [ship["symbol"]]}))
        return [*out, request("stop its operation", "DELETE", f"/operations/{op}")]


def _buyer(ship: dict[str, Any]) -> str | None:
    return (ship.get("incoming") or {}).get("buyer")


def _why(ship: dict[str, Any]) -> str:
    if ship["state"] == "working":
        return f"works in operation {ship['operation_id']}"
    if ship["state"] == "incoming":
        return "is being handed over; wait for it"
    return f"is being replaced ({ship['replacement']['cancelling']} is cancelled)"


def _ships_of(command: Any) -> list[str]:
    if hasattr(command, "ship_symbols"):
        return command.ship_symbols()
    ships = getattr(command, "ships", None)
    one = getattr(command, "ship", None)
    return list(ships) if isinstance(ships, list) else [one] if one else []
