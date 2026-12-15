"""The actor routes: list, start, inspect, pause, resume, cancel; any command."""
from typing import Annotated, Any

from fastapi import APIRouter, Body, status
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.schemas import (
    ActorView,
)
from runtime.control import CancelActor, Command, CommandResult, PauseActor, ResumeActor, StartActor

router = APIRouter()


@router.get("/actors", response_model=list[ActorView], tags=["actors"])
def list_actors(hq: Services, kind: str | None = None, paused: bool | None = None) -> list[ActorView]:
    """Running top-level actors (paused ones included), live. Finished ones: GET /actors/{actor_id}."""
    states = [a for a in hq.dispatcher.actors()
              if (kind is None or a["kind"] == kind) and (paused is None or bool(a.get("paused")) == paused)]
    return [ActorView.from_state(a) for a in states]


@router.post("/actors", status_code=status.HTTP_201_CREATED, response_model=CommandResult, tags=["actors"],
          responses=COMMAND_ERRORS)
async def start_actor(hq: Services, state: Annotated[dict[str, Any], Body(
        examples=[{"kind": "travel", "ship": "SHIP-1", "dest": "X1-AB12-C3"}])]) -> JSONResponse:
    """Start a top-level actor from a state as JSON; `kind` picks the actor (StartActor)."""
    return command_response(await hq.dispatcher.execute(StartActor(state=state)), status.HTTP_201_CREATED)


@router.get("/actors/{actor_id}", response_model=ActorView, tags=["actors"])
def get_actor(hq: Services, actor_id: str) -> ActorView:
    """One top-level actor: live if running, else as stored (finished ones too)."""
    state = hq.dispatcher.actor(actor_id)
    if state is None:
        raise HQError(404, f"unknown actor {actor_id}", "unknown_actor")
    return ActorView.from_state(state)


@router.post("/actors/{actor_id}/pause", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
async def pause_actor(hq: Services, actor_id: str) -> JSONResponse:
    """Pause after the step in flight (with the actors it spawned); it keeps its ships. Idempotent."""
    return command_response(await hq.dispatcher.execute(PauseActor(actor_id=actor_id)))


@router.post("/actors/{actor_id}/resume", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
async def resume_actor(hq: Services, actor_id: str) -> JSONResponse:
    """Undo a pause; the actor reconciles before its next step. Idempotent."""
    return command_response(await hq.dispatcher.execute(ResumeActor(actor_id=actor_id)))


@router.post("/actors/{actor_id}/cancel", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
async def cancel_actor(hq: Services, actor_id: str) -> JSONResponse:
    """Cancel after the step in flight (with the actors it spawned) and release its ships. Kept as history."""
    return command_response(await hq.dispatcher.execute(CancelActor(actor_id=actor_id)))


@router.post("/commands", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
async def run_command(hq: Services, command: Annotated[Command, Body()]) -> JSONResponse:
    """Any dispatcher command as JSON, discriminated by `type`: start, pause, resume, cancel, set_policy."""
    return command_response(await hq.dispatcher.execute(command))
