"""The fleet routes: every ship with its state, and holding or releasing idle ships (`/fleet/ships*`)."""
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.fleet_schemas import FleetShip
from runtime.control import CommandResult, HoldShips, ReleaseShips

router = APIRouter(prefix="/fleet", tags=["fleet"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


class ShipsBody(BaseModel):
    ships: list[str] = Field(min_length=1)


@router.get("/ships", response_model=list[FleetShip])
async def list_ships(hq: Services, state: str | None = None, operation: str | None = None,
               system: str | None = None) -> list[dict[str, Any]]:
    """Every ship of the dispatcher's last scan with its state (idle, working, incoming, held), the operation and
    role holding it, its place, and the requests that fit it now; filters: `state`, `operation` (an operation id, also
    matching a lent ship's home), `system`."""
    return [_labelled(s) for s in hq.dispatcher.fleet_ships(state, operation, system)]


def _labelled(ship: dict[str, Any]) -> dict[str, Any]:
    """A ship that works now (or is on its way to work) shows its last job's outcome as `previous_outcome`."""
    if ship["state"] not in ("working", "incoming") or not ship.get("last_outcome"):
        return ship
    return {**ship, "last_outcome": None, "previous_outcome": ship["last_outcome"]}


@router.get("/ships/{ship}", response_model=FleetShip)
async def get_ship(hq: Services, ship: str) -> dict[str, Any]:
    found = hq.dispatcher.fleet_ship(ship)
    if found is None:
        raise HQError(404, f"no ship {ship} in the dispatcher's last scan", "unknown_ship")
    return _labelled(found)


@router.post("/ships/hold", **RESULT)
async def hold_ships(hq: Services, body: ShipsBody) -> JSONResponse:
    """Keep idle ships from automation until released (idle -> held; held ones stay). A working or incoming ship is
    refused (409, with the request that frees it)."""
    refused = hq.dispatcher.refuse_ships(body.ships, "hold")
    return command_response(refused or await hq.dispatcher.execute(HoldShips(ships=body.ships)))


@router.post("/ships/release", **RESULT)
async def release_ships(hq: Services, body: ShipsBody) -> JSONResponse:
    """Give held ships back to automation (held -> idle; idle ones stay). A working or incoming ship, and one being
    replaced, is refused (409)."""
    refused = hq.dispatcher.refuse_ships(body.ships, "release")
    return command_response(refused or await hq.dispatcher.execute(ReleaseShips(ships=body.ships)))
