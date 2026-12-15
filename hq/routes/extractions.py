"""The extraction routes: running extraction actors, their ships by role, rates and transports needed."""
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from actors.extraction import ExtractionState, extraction_view
from hq.deps import COMMAND_ERRORS, Services, command_response
from runtime.control import (
    AddExtractionShips,
    CommandResult,
    MoveExtractors,
    RemoveExtractionShips,
    RemoveExtractionSite,
    SetExtractionSale,
)
from runtime.control.extraction import Sale

router = APIRouter(tags=["extraction"])
RESULT: dict[str, Any] = {"response_model": CommandResult, "responses": COMMAND_ERRORS}


class AddExtractionShipsBody(BaseModel):
    role: Literal["extractor", "transport", "store", "surveyor"]
    ships: list[str] = Field(min_length=1)
    site: str | None = None  # the site's waypoint (every role but transport)
    mode: Literal["MINE", "SIPHON"] | None = None  # a new site's mode (extractors only; default MINE)
    sale: Sale | None = None  # a new site's sale mode (default transport; existing sites keep theirs)
    drift: bool | None = None  # a far site: null finds out from the ships' tanks, false refuses one needing it


class SiteSaleBody(BaseModel):
    sale: Sale


class RemoveSiteBody(BaseModel):
    hold: bool = True


class RemoveExtractionShipsBody(BaseModel):
    ships: list[str] = Field(min_length=1)
    hold: bool = True


class MoveExtractorsBody(BaseModel):
    ships: list[str] = Field(min_length=1)
    waypoint: str
    mode: Literal["MINE", "SIPHON"] | None = None
    sale: Sale | None = None  # a new site's sale mode
    drift: bool | None = None  # as for adding ships


@router.get("/extractions")
def list_extractions(hq: Services) -> list[dict[str, Any]]:
    """Every running extraction: sites and ships by role, measured rates, `transports_needed`."""
    return [extraction_view(ExtractionState.model_validate(a)) for a in hq.dispatcher.actors()
            if a.get("kind") == "extraction"]


@router.get("/extractions/{actor_id}")
def get_extraction(hq: Services, actor_id: str) -> dict[str, Any]:
    """One extraction, running or finished."""
    state = hq.dispatcher.actor(actor_id)
    if state is None or state.get("kind") != "extraction":
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"no extraction {actor_id}")
    return extraction_view(ExtractionState.model_validate(state))


@router.post("/extractions/{actor_id}/ships", **RESULT)
async def add_ships(hq: Services, actor_id: str, body: AddExtractionShipsBody) -> JSONResponse:
    """Give free ships a role (AddExtractionShips); a new store or surveyor replaces the site's one."""
    command = AddExtractionShips(actor_id=actor_id, **body.model_dump())
    return command_response(await hq.dispatcher.execute(command))


@router.post("/extractions/{actor_id}/ships/remove", **RESULT)
async def remove_ships(hq: Services, actor_id: str, body: RemoveExtractionShipsBody) -> JSONResponse:
    """Take ships out after their cycle; held unless `hold` is false. `finishing`: still in a cycle."""
    command = RemoveExtractionShips(actor_id=actor_id, **body.model_dump())
    return command_response(await hq.dispatcher.execute(command))


@router.post("/extractions/{actor_id}/ships/move", **RESULT)
async def move_extractors(hq: Services, actor_id: str, body: MoveExtractorsBody) -> JSONResponse:
    """Send extractors to another site (a new one without a store if needed) after their cycle."""
    command = MoveExtractors(actor_id=actor_id, **body.model_dump())
    return command_response(await hq.dispatcher.execute(command))


@router.post("/extractions/{actor_id}/sites/{site}", **RESULT)
async def set_site_sale(hq: Services, actor_id: str, site: str, body: SiteSaleBody) -> JSONResponse:
    """Switch who sells the site's yield (SetExtractionSale), from each extractor's next cycle: `transport`
    (dedicated transports; with none, it keeps selling here and asks for one), `here` (the extractors sell at the
    market next to the site), `auto` (here, or transports once they net 25% more), `best` (the extractors carry
    their cargo to the best markets: manual only, discouraged)."""
    command = SetExtractionSale(actor_id=actor_id, site=site, sale=body.sale)
    return command_response(await hq.dispatcher.execute(command))


@router.post("/extractions/{actor_id}/sites/{site}/remove", **RESULT)
async def remove_site(hq: Services, actor_id: str, site: str, body: RemoveSiteBody | None = None) -> JSONResponse:
    """Wind a site down (RemoveExtractionSite): extractors finish their cycle, the store gives its cargo away, then
    the extractors, store and surveyor are held (unless `hold` is false) and the site is gone; an extraction
    without sites ends."""
    command = RemoveExtractionSite(actor_id=actor_id, site=site, hold=(body or RemoveSiteBody()).hold)
    return command_response(await hq.dispatcher.execute(command))
