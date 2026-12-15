"""The allocation routes: pools (multi-ship actors) and their ships, holds, and assigning a job by hand."""
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.pool_schemas import AddShipsBody, AssignJobBody, MoveShipsBody, PoolView, RemoveShipsBody, ShipsBody
from runtime.control import (
    AddShips,
    AssignJob,
    CommandResult,
    HoldShips,
    MoveShips,
    ReleaseShips,
    RemoveShips,
    StartPool,
)

router = APIRouter(tags=["allocation"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


@router.get("/pools", response_model=list[PoolView])
def list_pools(hq: Services) -> list[dict[str, Any]]:
    """Every running pool: its ships and what each copy is doing, and every other ship as a candidate."""
    return hq.dispatcher.pools()


@router.get("/pools/{actor_id}", response_model=PoolView)
def get_pool(hq: Services, actor_id: str) -> dict[str, Any]:
    """One pool, running or finished."""
    pool = hq.dispatcher.pool(actor_id)
    if pool is None:
        raise HQError(404, f"no pool {actor_id}", "unknown_operation")
    return pool


@router.post("/pools", status_code=status.HTTP_201_CREATED, **RESULT)
async def start_pool(hq: Services, body: StartPool) -> JSONResponse:
    """Start a pool running `template` once on each of `ships` (StartPool)."""
    return command_response(await hq.dispatcher.execute(body), status.HTTP_201_CREATED)


@router.post("/pools/{actor_id}/ships", **RESULT)
async def add_ships(hq: Services, actor_id: str, body: AddShipsBody) -> JSONResponse:
    """Add free ships to a running pool; they start a copy at once (AddShips). A hold on them is lifted."""
    return command_response(await hq.dispatcher.execute(AddShips(actor_id=actor_id, **body.model_dump())))


@router.post("/pools/{actor_id}/ships/remove", **RESULT)
async def remove_ships(hq: Services, actor_id: str, body: RemoveShipsBody) -> JSONResponse:
    """Take ships (by id or count) out of a running pool; they are held unless `hold` is false (RemoveShips).
    With `allow_finish_task`, ships whose copy is in its task are listed in `finishing` until it ends."""
    return command_response(await hq.dispatcher.execute(RemoveShips(actor_id=actor_id, **body.model_dump())))


@router.post("/pools/{actor_id}/ships/move", **RESULT)
async def move_ships(hq: Services, actor_id: str, body: MoveShipsBody) -> JSONResponse:
    """Move ships (by id or count) from this pool to `to_actor_id` (MoveShips). With `allow_finish_task` it returns
    at once and completes in the background (events dispatcher.ships_moved / dispatcher.allocation_failed)."""
    command = MoveShips(from_actor_id=actor_id, **body.model_dump())
    return command_response(await hq.dispatcher.execute(command))


@router.post("/ships/hold", **RESULT)
async def hold_ships(hq: Services, body: ShipsBody) -> JSONResponse:
    """Keep ships from the dispatcher until released or the next policy (HoldShips)."""
    return command_response(await hq.dispatcher.execute(HoldShips(ships=body.ships)))


@router.post("/ships/release", **RESULT)
async def release_ships(hq: Services, body: ShipsBody) -> JSONResponse:
    """Give held ships back to the dispatcher (ReleaseShips)."""
    return command_response(await hq.dispatcher.execute(ReleaseShips(ships=body.ships)))


@router.post("/ships/{ship}/assign", status_code=status.HTTP_201_CREATED, **RESULT)
async def assign_job(hq: Services, ship: str, body: AssignJobBody) -> JSONResponse:
    """Start a job kind on a free ship now, whatever the policy says (AssignJob). With `replace`, the single-ship
    actor holding the ship is cancelled first, in the same call (its id in `cancelled`); a pool or extraction ship is
    refused (409, naming its remove route)."""
    command = AssignJob(ship=ship, job=body.job, params=body.params, replace=body.replace)
    return command_response(await hq.dispatcher.execute(command), status.HTTP_201_CREATED)
