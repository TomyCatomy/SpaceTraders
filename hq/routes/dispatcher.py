"""What the dispatcher knows: its last scan, the targets refused for good, and its policy."""
from datetime import datetime

from fastapi import APIRouter
from pydantic import BaseModel

from actors.dispatcher import DispatcherPolicy
from actors.jobs import ShipInfo
from hq.deps import Services

router = APIRouter(tags=["automation"])


class DispatcherView(BaseModel):
    actor_id: str | None
    now: datetime  # the clock the actors run on
    scanned_at: datetime | None  # when the ships were last scanned
    ships: dict[str, ShipInfo]  # as of that scan
    refused: dict[str, list[str]]  # job -> targets it failed on for good (e.g. `survey_sites`)
    policy: DispatcherPolicy


@router.get("/dispatcher", response_model=DispatcherView)
async def get_dispatcher(hq: Services) -> DispatcherView:
    state = hq.dispatcher.scan_state()
    return DispatcherView(actor_id=hq.dispatcher.actor_id, now=hq.clock.now(), scanned_at=state.scanned_at,
                          ships=state.ships, refused=state.refused, policy=state.policy)
