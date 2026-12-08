"""What every HQ route shares: the services, cache and settings as FastAPI dependencies, and command results."""
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from hq.services import HQServices
from hq.settings import HQSettings
from runtime.cache import CacheReader
from runtime.control import CommandResult, ErrorKind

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
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "HQ is not running")
    return hq


Services = Annotated[HQServices, Depends(get_services)]


def get_cache(hq: Services) -> CacheReader:
    if hq.cache is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no cache configured")
    return hq.cache


Cache = Annotated[CacheReader, Depends(get_cache)]


def get_settings(request: Request) -> HQSettings:
    return request.app.state.settings


Settings = Annotated[HQSettings, Depends(get_settings)]


def command_response(result: CommandResult, success: int = status.HTTP_200_OK) -> JSONResponse:
    code = success if result.ok else ERROR_STATUS.get(result.error_kind, status.HTTP_400_BAD_REQUEST)
    return JSONResponse(result.model_dump(mode="json"), status_code=code)
