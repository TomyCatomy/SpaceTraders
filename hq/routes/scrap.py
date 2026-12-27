"""Scrapping a ship (actors/scrap/): it flies to a shipyard and is sold for good."""
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse

import actors.scrap  # noqa: F401  (registers the actor, also for resuming stored ones)
from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from runtime.control import CommandResult, StartActor

router = APIRouter(prefix="/fleet", tags=["fleet"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS,
                          "status_code": status.HTTP_201_CREATED}


@router.post("/ships/{ship}/scrap", **RESULT)
async def scrap_ship(hq: Services, ship: str) -> JSONResponse:
    """Sell the ship for good: it sells what it holds, flies to a shipyard and is scrapped (actor `scrap_ship`;
    held ships too); with no shipyard in its system it jumps to the nearest one, else the actor fails.
    404 `unknown_ship`, 422 `command_ship`, 409 while an operation holds it."""
    info = hq.dispatcher.scan_state().ships.get(ship)
    if info is None:
        raise HQError(404, f"no ship {ship} in the dispatcher's last scan", "unknown_ship")
    if info.role == "COMMAND":
        raise HQError(422, f"{ship} is the command ship: it is never scrapped", "command_ship")
    refused = hq.dispatcher.refuse_ships([ship], "scrap")
    command = StartActor(state={"kind": "scrap_ship", "ship": ship})
    return command_response(refused or await hq.dispatcher.execute(command), status.HTTP_201_CREATED)
