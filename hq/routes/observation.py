"""What a controller's tick takes from the running dispatcher, in one consistent answer (scripts/startup)."""
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from actors.jobs import ShipInfo
from hq.deps import Services

router = APIRouter(tags=["automation"])


class ObservationView(BaseModel):
    scanned_at: datetime | None  # when the ships below were scanned
    ships: list[ShipInfo]  # the dispatcher's last scan, in its order
    policy: dict[str, Any]
    refused: dict[str, list[str]]  # job -> targets it failed on for good
    leased: list[str]  # ships some actor holds
    held: list[str]  # ships kept from automation (POST /fleet/ships/hold)
    incoming: int  # ships being handed over
    actors: list[dict[str, Any]]  # the running top-level actors, per kind the fields a controller decides by
    operations: list[dict[str, Any]]  # as GET /operations
    history: list[dict[str, Any]]  # as GET /operations?finished=true


@router.get("/observation", response_model=ObservationView)
async def observation(hq: Services) -> dict[str, Any]:
    """The dispatcher's scan, rules, leases and operations as of one moment (async: taken on the event loop)."""
    return hq.dispatcher.observation()
