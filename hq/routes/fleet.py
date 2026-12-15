"""The fleet routes: every ship with its state, and holding or releasing idle ships (`/fleet/ships*`)."""
from typing import Any

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.fleet_conflicts import conflict, unknown
from hq.fleet_schemas import FleetShip
from hq.pool_schemas import ShipsBody
from runtime.control import CommandResult, HoldShips, ReleaseShips

router = APIRouter(prefix="/fleet", tags=["fleet"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


@router.get("/ships", response_model=list[FleetShip])
def list_ships(hq: Services, state: str | None = None, operation: str | None = None,
               system: str | None = None) -> list[dict[str, Any]]:
    """Every ship of the dispatcher's last scan with its state (idle, working, incoming, held), the operation and
    role holding it, its place, and the requests that fit it now; filters: `state`, `operation` (an operation id, also
    matching a lent ship's home), `system`."""
    return hq.dispatcher.fleet_ships(state, operation, system)


@router.get("/ships/{ship}", response_model=FleetShip)
def get_ship(hq: Services, ship: str) -> dict[str, Any]:
    found = hq.dispatcher.fleet_ship(ship)
    if found is None:
        raise HTTPException(404, f"no ship {ship} in the dispatcher's last scan")
    return found


@router.post("/ships/hold", **RESULT)
async def hold_ships(hq: Services, body: ShipsBody) -> JSONResponse:
    """Keep idle ships from automation until released (idle -> held; held ones stay). A working or incoming ship is
    refused (409, with the request that frees it)."""
    refused = _refusal(hq, body.ships, {"working", "incoming"}, "hold")
    return refused or command_response(await hq.dispatcher.execute(HoldShips(ships=body.ships)))


@router.post("/ships/release", **RESULT)
async def release_ships(hq: Services, body: ShipsBody) -> JSONResponse:
    """Give held ships back to automation (held -> idle; idle ones stay). A working or incoming ship, and one being
    replaced, is refused (409)."""
    refused = _refusal(hq, body.ships, {"working", "incoming"}, "release")
    return refused or command_response(await hq.dispatcher.execute(ReleaseShips(ships=body.ships)))


def _refusal(hq: Services, symbols: list[str], refuse: set[str], verb: str) -> JSONResponse | None:
    ships = [hq.dispatcher.fleet_ship(s) for s in symbols]
    if any(s is None for s in ships):
        return unknown([s for s, found in zip(symbols, ships, strict=True) if found is None])
    blocked = [s for s in ships if s["state"] in refuse or (verb == "release" and s["replacement"])]
    pools = {s["operation_id"] for s in blocked if s["operation_id"] and hq.dispatcher.pool(s["operation_id"])}
    return conflict(blocked, verb, pools) if blocked else None
