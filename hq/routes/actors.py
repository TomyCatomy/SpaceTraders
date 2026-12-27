"""The low-level actor routes: list, start a raw actor from a state, inspect (lifecycle: `/operations/{id}`)."""
from typing import Annotated, Any

from fastapi import APIRouter, Body, status
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.schemas import ActorView, LeaseView
from runtime.control import CommandResult, StartActor

router = APIRouter()


@router.get("/actors", response_model=list[ActorView], tags=["actors"])
async def list_actors(hq: Services, kind: str | None = None, paused: bool | None = None) -> list[ActorView]:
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
async def get_actor(hq: Services, actor_id: str) -> ActorView:
    """One top-level actor: live if running, else as stored (finished ones too)."""
    state = hq.dispatcher.actor(actor_id)
    if state is None:
        raise HQError(404, f"unknown actor {actor_id}", "unknown_actor")
    return ActorView.from_state(state)


@router.get("/leases", response_model=list[LeaseView], tags=["actors"])
async def list_leases(hq: Services) -> list[dict[str, Any]]:
    """Every held resource with its actor, joined with the cache's copy of the ship (a debugging view: who holds a
    ship, with the operation and role, is `GET /fleet/ships`)."""
    return hq.dispatcher.leases()
