"""The operation routes (read only): the kinds, the operations of the agent, and one operation's detail."""
from typing import Any

from fastapi import APIRouter

from hq.deps import Services
from hq.errors import HQError
from hq.operation_schemas import KindView, OperationItem, OperationView

router = APIRouter(tags=["operations"])


@router.get("/operations/kinds", response_model=list[KindView])
def list_kinds(hq: Services, include: str | None = None) -> list[dict[str, Any]]:
    """The operation kinds with their roles, limits and run mode; `include=internal` adds the internal ones."""
    return hq.dispatcher.operation_kinds(include == "internal")


@router.get("/operations/kinds/{kind}", response_model=KindView)
def get_kind(hq: Services, kind: str) -> dict[str, Any]:
    found = [k for k in hq.dispatcher.operation_kinds(True) if k["kind"] == kind]
    if not found:
        raise HQError(404, f"unknown operation kind {kind}", "unknown_kind")
    return found[0]


@router.get("/operations", response_model=list[OperationItem])
def list_operations(hq: Services, status: str | None = None, kind: str | None = None, ship: str | None = None,
                    finished: bool = False, include: str | None = None) -> list[dict[str, Any]]:
    """Running operations (paused and waiting ones too, oldest first); `finished=true` adds the finished ones
    (history); filters: `status`, `kind`, `ship` (a member). `include=internal` adds actors that are no operator
    kind (a travel, a fetch). One status enum: starting, running, waiting, paused, done, failed, stopped."""
    return [o for o in hq.dispatcher.operations(finished, include == "internal")
            if (status is None or o["status"] == status) and (kind is None or o["kind"] == kind)
            and (ship is None or any(m["ship"] == ship for m in o["ships"]))]


@router.get("/operations/{operation_id}", response_model=OperationView)
def get_operation(hq: Services, operation_id: str) -> dict[str, Any]:
    """One operation, running or finished, with its params, history, loans and the actors it spawned."""
    found = hq.dispatcher.operation(operation_id)
    if found is None:
        raise HQError(404, f"unknown operation {operation_id}", "unknown_operation")
    return found
