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

router = APIRouter()


@router.get("/health", response_model=Health, tags=["status"])
def health(hq: Services) -> Health:
    """Liveness, actor counts and the API scheduler's queue (`ApiScheduler.stats()`)."""
    actors = hq.dispatcher.actors()
    scheduler = SchedulerView(**asdict(hq.scheduler.stats())) if hq.scheduler is not None else None
    return Health(status="ok", dispatcher_actor_id=getattr(hq.dispatcher, "actor_id", None),
                  actors=ActorCounts(running=len(actors), paused=sum(1 for a in actors if a.get("paused")),
                                     by_kind=dict(Counter(a["kind"] for a in actors))),
                  scheduler=scheduler)
