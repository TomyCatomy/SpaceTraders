"""What every HQ route shares: the services, cache and settings as FastAPI dependencies, and command results."""
from typing import Annotated, Any

from fastapi import Depends, Request, status
from fastapi.responses import JSONResponse

from hq.errors import HQError
from hq.services import HQServices
from hq.settings import HQSettings
from runtime.cache import CacheReader
from runtime.control import CommandResult, ErrorKind
from runtime.state import BaseState
from runtime.state.copying import copy_state

ERROR_STATUS = {
    ErrorKind.NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorKind.CONFLICT: status.HTTP_409_CONFLICT,
    ErrorKind.INVALID: 422,  # Unprocessable Content
    ErrorKind.UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorKind.UNSUPPORTED: status.HTTP_501_NOT_IMPLEMENTED,
}
COMMAND_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": CommandResult, "description": f"ok=false, error_kind={kind.value}"}
    for kind, code in ERROR_STATUS.items()
}


def get_services(request: Request) -> HQServices:
    hq = getattr(request.app.state, "hq", None)
    if hq is None:
        raise HQError(503, "HQ is not running", "hq_not_running")
    return hq


Services = Annotated[HQServices, Depends(get_services)]


def get_cache(hq: Services) -> CacheReader:
    if hq.cache is None:
        raise HQError(404, "no cache configured", "no_cache")
    return hq.cache


Cache = Annotated[CacheReader, Depends(get_cache)]


# A sync route runs in a worker thread while the loop changes what the dispatcher holds: iterating it there can
# raise "dictionary changed size during iteration". So a route that reads the dispatcher is `async def` (on the loop),
# or, if it is slow, takes a copy made on the loop by one of these async dependencies and works on that.
async def running_actors(hq: Services) -> list[dict[str, Any]]:
    return hq.dispatcher.actors()


RunningActors = Annotated[list[dict[str, Any]], Depends(running_actors)]


def copies_of(*kinds: str):
    """A dependency: copies of the live states of the running actors of `kinds` (no dump and parse of them all)."""
    async def states(hq: Services) -> list[BaseState]:
        return [copy_state(s) for s in hq.dispatcher.live_states() if s.kind in kinds]
    return Depends(states)


def get_settings(request: Request) -> HQSettings:
    return request.app.state.settings


Settings = Annotated[HQSettings, Depends(get_settings)]


def command_response(result: CommandResult, success: int = status.HTTP_200_OK) -> JSONResponse:
    code = success if result.ok else ERROR_STATUS.get(result.error_kind, status.HTTP_400_BAD_REQUEST)
    return JSONResponse(result.model_dump(mode="json"), status_code=code)
