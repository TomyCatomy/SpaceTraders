"""Ready-made fixes for refusals of the operation routes, and `take` (start with ships out of their pools)."""
from typing import Any

from hq.deps import Services
from runtime.control import CommandResult, ErrorKind, Fix, RemoveMembers, StartOperation, failure, request


class StartBody(StartOperation):
    """`POST /operations`: `StartOperation` plus `take`: ships that work in another operation's live role are taken
    out of it first (held, then lifted by this start); without it such a ship is refused (`ship_in_operation`)."""
    take: bool = False

    def command(self) -> StartOperation:
        return StartOperation(**self.model_dump(exclude={"take"}))


def _busy(hq: Services, symbols: list[str]) -> list[dict[str, Any]]:
    views = (hq.dispatcher.fleet_ship(s) for s in symbols)
    return [v for v in views if v and v["state"] == "working" and v["operation_id"] and not v["lent"]]


async def _remove(hq: Services, view: dict[str, Any]) -> CommandResult:
    """Remove the ship, a cyclical copy finishing its task first (other operations remove it at once)."""
    command = RemoveMembers(operation_id=view["operation_id"], ships=[view["symbol"]], finish_task=True)
    result = await hq.dispatcher.execute(command)
    if result.ok or "finish_task" not in (result.error or ""):
        return result
    return await hq.dispatcher.execute(command.model_copy(update={"finish_task": False}))


async def take_ships(hq: Services, body: StartBody) -> CommandResult | None:
    """Take each busy ship out of its operation (RemoveMembers: the members protocol, `finish_task`: a ship mid-cycle
    ends it first); the first refusal, else a `ships_finishing` refusal naming the ships still finishing (they are held
    and leave when their cycle ends: send the start again, its `fix`), else None."""
    finishing: list[str] = []
    for view in _busy(hq, body.ship_symbols()):
        result = await _remove(hq, view)
        if not result.ok:
            return result.model_copy(update={"error": f"take: could not free {view['symbol']}: {result.error}"})
        finishing += result.finishing
    if not finishing:
        return None
    again = request("start again once they have left", "POST", "/operations",
                    {**body.model_dump(mode="json", exclude_defaults=True), "take": True})
    return failure(f"take: {', '.join(finishing)} finish their cycle first (taken out, held, leaving when it ends): "
                   "send the start again then", ErrorKind.CONFLICT, code="ships_finishing", fix=[again],
                   ships=finishing, finishing=finishing)


def start_fix(hq: Services, body: StartBody, result: CommandResult) -> CommandResult:
    """A `ship_in_operation` refusal gets, first, the same start with `take: true`, then the removals it stands for."""
    if result.ok or result.code != "ship_in_operation" or body.take:
        return result
    busy = _busy(hq, body.ship_symbols())
    again = request("take the ships out of their operations, then start", "POST", "/operations",
                    {**body.model_dump(mode="json", exclude_defaults=True), "take": True})
    removals = [request(f"remove {v['symbol']} from {v['operation_id']}", "POST",
                        f"/operations/{v['operation_id']}/ships/remove", {"ships": [v["symbol"]]}) for v in busy]
    return result.model_copy(update={"fix": [again, *removals, *(f for f in result.fix if f not in removals)]})


def site_fix(hq: Services, operation_id: str, body: dict[str, Any], result: CommandResult) -> CommandResult:
    """An add refused for a missing `site` names the field and lists the operation's sites as ready requests."""
    if result.ok or "needs a site" not in (result.error or ""):
        return result
    sites = [s["waypoint"] for s in hq.dispatcher.operation_sites(operation_id) or []]
    fix: list[Fix] = [request(f"add at {w}", "POST", f"/operations/{operation_id}/ships", {**body, "site": w})
                      for w in sites]
    text = (f"{result.error}: give `site`, the waypoint it works at"
            + (f" (this operation's: {', '.join(sites)})" if sites else "; a new site also needs `mode`"))
    return result.model_copy(update={"error": text, "fix": [*result.fix, *fix]})


def move_fix(hq: Services, operation_id: str, body: dict[str, Any], result: CommandResult) -> CommandResult:
    """An add refused because ships work in another operation gets, first, the one-step moves (no remove-then-add)."""
    if result.ok or result.code != "ship_in_operation":
        return result
    moves = [request(f"move {v['symbol']} from {v['operation_id']} here", "POST",
                     f"/operations/{v['operation_id']}/ships/move",
                     {k: val for k, val in {"ships": [v["symbol"]], "to": operation_id, "to_role": body.get("role"),
                                            "site": body.get("site"), "mode": body.get("mode")}.items()
                      if val is not None})
             for v in _busy(hq, body.get("ships", [])) if v["operation_id"] != operation_id]
    return result.model_copy(update={"fix": [*moves, *(f for f in result.fix if f not in moves)]})
