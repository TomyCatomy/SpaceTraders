"""The operation site routes (kinds with sites, i.e. extraction): list, switch who sells, wind a site down."""
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from hq.deps import COMMAND_ERRORS, Services, command_response
from hq.errors import HQError
from hq.operation_bodies import Known, SiteBody
from runtime.control import CommandResult, RemoveExtractionSite, SetExtractionSale

router = APIRouter(prefix="/operations/{operation_id}/sites", tags=["operations"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


@router.get("")
def list_sites(hq: Services, operation: Known) -> list[dict[str, Any]]:
    """The sites of a running operation that has them: ships by role, sale mode, measured rates."""
    sites = hq.dispatcher.operation_sites(operation["id"])
    if sites is None:
        raise HQError(404, f"operation {operation['id']} has no sites (or is not running)", "no_sites")
    return sites


@router.patch("/{waypoint}", **RESULT)
async def set_site(hq: Services, operation: Known, waypoint: str, body: SiteBody) -> JSONResponse:
    """Switch who sells the site's yield, from each extractor's next cycle: `transport` (dedicated transports),
    `here` (the extractors sell at the market next to the site), `auto` (here, or transports once they net 25%
    more), `best` (extractors carry it away: manual only, discouraged). A site's drift is set when its ships join."""
    command = SetExtractionSale(actor_id=operation["id"], site=waypoint, sale=body.sale)
    return command_response(await hq.dispatcher.execute(command))


@router.delete("/{waypoint}", **RESULT)
async def remove_site(hq: Services, operation: Known, waypoint: str, release: bool = False) -> JSONResponse:
    """Wind a site down: extractors finish their cycle, the store gives its cargo away, then its extractors, store and
    surveyor are held (idle with `release=true`) and the site is gone; an operation without sites ends."""
    command = RemoveExtractionSite(actor_id=operation["id"], site=waypoint, hold=not release)
    return command_response(await hq.dispatcher.execute(command))
