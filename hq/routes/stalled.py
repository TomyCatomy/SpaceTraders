"""GET /actors/stalled: what needs a look at a check-in (read-only)."""
from fastapi import APIRouter, Query

from hq.deps import Services
from hq.stalled_schemas import DEFAULT_STALLED_MINUTES, StalledView

router = APIRouter()


@router.get("/actors/stalled", response_model=StalledView, tags=["actors"])
async def stalled(hq: Services, minutes: float = Query(DEFAULT_STALLED_MINUTES, gt=0)) -> StalledView:
    """Running, unpaused actors that have run steps without progress for `minutes` (re-arming `busy_until`, or
    cycling through the same few states; a long wait such as a flight is not stalled), and ships no actor has held
    for that long, held from the dispatcher or not. Actors that wait by design (a `stay`, a station awaiting its
    handover, a probe between refreshes) are never listed in `actors`, nor their ships in `ships`: they are under
    `parked`, with where they are. Check it at every check-in."""
    return StalledView.model_validate(hq.dispatcher.stalled(minutes))
