"""The operation member routes: list, add, remove and move ships by role, whatever the operation's kind."""
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.operation_bodies import AddBody, Known, MemberShip, MoveBody, RemoveBody
from hq.operation_fixes import move_fix, site_fix
from runtime.control import AddMembers, CommandResult, MoveMembers, RemoveMembers

router = APIRouter(prefix="/operations/{operation_id}", tags=["operations"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


@router.get("/ships", response_model=list[MemberShip])
async def list_members(hq: Services, operation: Known) -> list[dict[str, Any]]:
    """The operation's members (role, site, lent) with each ship's fleet state and place."""
    out = []
    for member in operation["ships"]:
        ship = hq.dispatcher.fleet_ship(member["ship"])
        out.append({**member, **_lent_with(operation["id"], ship), "state": ship and ship["state"],
                    "eligible_at": ship and ship["eligible_at"], "location": ship and ship["location"]})
    return out


def _lent_with(operation_id: str, ship: dict[str, Any] | None) -> dict[str, str | None]:
    """Who a lent member is lent from (a borrowed ship) or to (a pool's lent ship), from the loan record."""
    if ship is None or not ship["lent"]:
        return {}
    home = ship["home_operation_id"]
    return {"lent_to": ship["operation_id"]} if home == operation_id else {"lent_from": home}


@router.post("/ships", **RESULT)
async def add_members(hq: Services, operation: Known, body: AddBody) -> JSONResponse:
    """Give free ships a role in the running operation (a hold on them is lifted), and/or `buy` ships into it (each
    is handed over the moment it is bought; the `{buy}` entries of `POST /operations`). Refused when the role cannot
    change while it runs (409 `role_not_live`), the ship is busy (409 `ship_in_operation`, with the requests that
    free it) or does not meet the role's prerequisites (422)."""
    command = AddMembers(operation_id=operation["id"], **body.model_dump())
    sent = body.model_dump(exclude_defaults=True)
    return command_response(move_fix(hq, operation["id"], sent, site_fix(hq, operation["id"], sent,
                                                                         await hq.dispatcher.execute(command))))


@router.post("/ships/remove", **RESULT)
async def remove_members(hq: Services, operation: Known, body: RemoveBody) -> JSONResponse:
    """Take ships (by id or `count`, optionally of one `role`) out; held unless `release`. `finishing` lists those that
    stay busy until their cycle or task ends (`finish_task` lets a cyclical copy end its task first)."""
    command = RemoveMembers(operation_id=operation["id"], **body.model_dump())
    return command_response(await hq.dispatcher.execute(command))


@router.delete("/ships/{ship}", **RESULT)
async def remove_member(hq: Services, operation: Known, ship: str, finish_task: bool = False,
                        release: bool = False) -> JSONResponse:
    """Sugar for removing one ship."""
    command = RemoveMembers(operation_id=operation["id"], ships=[ship], finish_task=finish_task, release=release)
    return command_response(await hq.dispatcher.execute(command))


@router.post("/ships/move", **RESULT)
async def move_members(hq: Services, operation: Known, body: MoveBody) -> JSONResponse:
    """Move ships to another operation (`to`, as `to_role`), or, with no `to`, to another `site` of this one. With
    `finish_task` a move between operations returns at once and completes in the background (events
    dispatcher.ships_moved / dispatcher.allocation_failed)."""
    if body.to is not None and hq.dispatcher.operation(body.to) is None:
        raise HQError(404, f"unknown operation {body.to}", "unknown_operation")
    command = MoveMembers(operation_id=operation["id"], **body.model_dump())
    return command_response(await hq.dispatcher.execute(command))
