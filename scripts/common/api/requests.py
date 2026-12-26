"""Which HQ request each command is: (method, path, httpx keyword arguments)."""
from functools import singledispatch
from typing import Any

from scripts.common.api import automation as a
from scripts.common.api import commands as c

Request = tuple[str, str, dict[str, Any]]


def _json(command: Any, *path_fields: str, **options: Any) -> dict[str, Any]:
    return {"json": command.model_dump(mode="json", exclude=set(path_fields), **options)}


@singledispatch
def request_of(command: Any) -> Request:
    raise TypeError(f"no HQ request for {type(command).__name__}")


@request_of.register
def _(command: c.StartOperation) -> Request:
    return "POST", "/operations", _json(command)


@request_of.register
def _(command: c.AddMembers) -> Request:
    return "POST", f"/operations/{command.operation_id}/ships", _json(command, "operation_id")


@request_of.register
def _(command: c.RemoveMembers) -> Request:
    return "POST", f"/operations/{command.operation_id}/ships/remove", _json(command, "operation_id")


@request_of.register
def _(command: c.MoveMembers) -> Request:
    return "POST", f"/operations/{command.operation_id}/ships/move", _json(command, "operation_id")


@request_of.register
def _(command: c.StopOperation) -> Request:
    return "DELETE", f"/operations/{command.operation_id}", {"params": {"release": command.release}}


@request_of.register
def _(command: c.UpdateOperation) -> Request:
    return "PATCH", f"/operations/{command.operation_id}", _json(command, "operation_id", exclude_none=True)


@request_of.register
def _(command: c.SetExtractionSale) -> Request:
    path = f"/operations/{command.actor_id}/sites/{command.site}"
    return "PATCH", path, _json(command, "actor_id", "site", exclude_unset=True)


@request_of.register
def _(command: c.StartActor) -> Request:
    return "POST", "/actors", {"json": command.state}


@request_of.register
def _(command: a.AddRule) -> Request:
    return "POST", "/automation/rules", {"json": {**command.rule, "position": command.position}}


@request_of.register
def _(command: a.UpdateRule) -> Request:
    return "PATCH", f"/automation/rules/{command.rule_id}", {"json": command.changes}


@request_of.register
def _(command: a.DeleteRule) -> Request:
    return "DELETE", f"/automation/rules/{command.rule_id}", {}


@request_of.register
def _(command: a.OrderRules) -> Request:
    return "POST", "/automation/rules/order", _json(command)


@request_of.register
def _(command: a.SetAutomation) -> Request:
    return "PATCH", "/automation", {"json": command.changes}


@request_of.register
def _(command: c.ScrapShip) -> Request:
    return "POST", f"/fleet/ships/{command.ship}/scrap", {}


@request_of.register
def _(command: c.BuyShips) -> Request:
    return "POST", "/ships/buy", _json(command, exclude_none=True)


@request_of.register
def _(command: c.SetTradingSettings) -> Request:
    return "PUT", "/settings/trading", _json(command)
