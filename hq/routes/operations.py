"""The operation routes (read only): the kinds, the operations of the agent, and one operation's detail."""
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.operation_fixes import StartBody, start_fix, take_ships
from hq.operation_schemas import KindView, OperationItem, OperationView
from runtime.control import CommandResult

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


@router.post("/operations", status_code=201, response_model=OperationView,
             responses={**COMMAND_ERRORS, 409: {"model": CommandResult}})
async def start_operation(hq: Services, body: StartBody) -> Any:
    """Start an operation of a kind (`GET /operations/kinds`): `ships` by role (existing ships, or `{buy: {type, ...}}`
    entries bought into it; with only buy entries it exists as `starting` until its first ship arrives), `params` by
    the kind's schema. Returns the operation (201, `Location`). Everything is checked first; refusals have a `code`
    (`unknown_kind`, `bad_params`, `unknown_ship`, `prerequisites_not_met`, `ship_in_operation`, `needs_replace`,
    `role_full`, `role_not_live`, `no_market_data`, `no_shipyard`, `limit_one_running`, ...) and the requests that
    fix it. `title` and `labels` are stored and listed. `take: true` first takes ships that work in another
    operation's live role (a pool) out of it; the refusal's first `fix` is this very request with `take`."""
    if body.take and (refused := await take_ships(hq, body)):
        return command_response(refused)
    result = start_fix(hq, body, await hq.dispatcher.execute(body.command()))
    if not result.ok or result.actor_id is None:
        return command_response(result)
    return JSONResponse(hq.dispatcher.operation(result.actor_id), 201,
                        headers={"Location": f"/operations/{result.actor_id}"})


@router.get("/operations", response_model=list[OperationItem])
async def list_operations(hq: Services, status: str | None = None, kind: str | None = None, ship: str | None = None,
                    finished: bool = False, include: str | None = None) -> list[dict[str, Any]]:
    """Running operations (paused and waiting ones too, oldest first); `finished=true` adds the finished ones
    (history); filters: `status`, `kind` (or an actor kind, e.g. `contract_plan`), `ship` (a member).
    `include=internal` adds actors that are no operator kind (a travel, a fetch).
    One status enum: starting, running, waiting, paused, done, failed, stopped."""
    return [o for o in hq.dispatcher.operations(finished, include == "internal")
            if (status is None or o["status"] == status) and (kind is None or kind in (o["kind"], o["actor_kind"]))
            and (ship is None or any(m["ship"] == ship for m in o["ships"]))]


@router.get("/operations/{operation_id}", response_model=OperationView)
async def get_operation(hq: Services, operation_id: str) -> dict[str, Any]:
    """One operation, running or finished, with its params, history, loans and the actors it spawned."""
    found = hq.dispatcher.operation(operation_id)
    if found is None:
        raise HQError(404, f"unknown operation {operation_id}", "unknown_operation")
    return found
