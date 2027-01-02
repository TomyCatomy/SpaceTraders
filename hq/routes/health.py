"""GET /health: liveness, actor counts and the API scheduler's queue."""
from collections import Counter
from dataclasses import asdict

from fastapi import APIRouter

from hq.deps import Services
from hq.schemas import (
    ActorCounts,
    Health,
    SchedulerView,
)
from hq.stalled_schemas import DEFAULT_STALLED_MINUTES, StalledCounts
from hq.usage_schemas import UsageTotalsView

router = APIRouter()


@router.get("/health", response_model=Health, tags=["status"])
async def health(hq: Services) -> Health:
    """Liveness, actor counts, the API scheduler's queue (`ApiScheduler.stats()`) and stalled actors / idle ships
    (counts of `GET /actors/stalled`)."""
    actors = hq.dispatcher.live_states()
    scheduler = SchedulerView(**asdict(hq.scheduler.stats())) if hq.scheduler is not None else None
    if scheduler is not None and hq.api_usage is not None:
        scheduler.recorded = UsageTotalsView.model_validate(hq.api_usage.totals())
    return Health(status="ok", dispatcher_actor_id=getattr(hq.dispatcher, "actor_id", None),
                  actors=ActorCounts(running=len(actors), paused=sum(1 for a in actors if a.paused),
                                     by_kind=dict(Counter(a.kind for a in actors))),
                  scheduler=scheduler, stalled=StalledCounts.of(hq.dispatcher.stalled(DEFAULT_STALLED_MINUTES)))
