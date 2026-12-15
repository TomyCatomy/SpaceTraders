"""The operation lifecycle routes: pause, resume, stop, and edit."""
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.operation_bodies import Known, PatchBody
from hq.operation_schemas import OperationView
from runtime.control import CommandResult, PauseActor, ResumeActor, StopOperation, UpdateOperation

router = APIRouter(prefix="/operations/{operation_id}", tags=["operations"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


@router.post("/pause", **RESULT)
async def pause_operation(hq: Services, operation: Known) -> JSONResponse:
    """Pause after the step in flight (with the actors it spawned); it keeps its ships. Idempotent; 409
    `operation_finished` once it is over."""
    return command_response(await hq.dispatcher.execute(PauseActor(actor_id=operation["id"])))


@router.post("/resume", **RESULT)
async def resume_operation(hq: Services, operation: Known) -> JSONResponse:
    """Undo a pause; each actor reconciles before its next step. Idempotent."""
    return command_response(await hq.dispatcher.execute(ResumeActor(actor_id=operation["id"])))


@router.delete("", **RESULT)
async def stop_operation(hq: Services, operation: Known, release: bool = False) -> JSONResponse:
    """Stop the operation (status `stopped`, kept as history). Its ships (`ships` in the answer) are held, or left idle
    with `release=true`; a loaned ship goes back to its home. Idempotent on a finished operation."""
    return command_response(await hq.dispatcher.execute(StopOperation(operation_id=operation["id"], release=release)))


@router.patch("", response_model=OperationView, responses=COMMAND_ERRORS)
async def edit_operation(hq: Services, operation: Known, body: PatchBody) -> Any:
    """Change `title`, `labels` and `params`: only the kind's live ones (`x-live` in its schema; a pool's change its
    copies too), else 422 `bad_params`. `target` sets how many ships the operation should have: `{"ships": 6,
    "roles": {"transport": 2}, "buy": {"ship_type": ..., "credit_reserve": ..., "max_price": ...}}`; the dispatcher
    fills a shortfall from idle ships, then (with `buy`) by one purchase at a time; `{}` removes it. 422 `bad_target`,
    409 `role_not_live` / `no_shipyard` / `not_running`. Returns the operation."""
    result = await hq.dispatcher.execute(UpdateOperation(operation_id=operation["id"], **body.model_dump()))
    return hq.dispatcher.operation(operation["id"]) if result.ok else command_response(result)
