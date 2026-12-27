"""The ranking of the probes' market reads (actors/market_rank/): the waterline and its history."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict

from hq.deps import Services

router = APIRouter()


class Addition(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    waterline: float
    waterline_market: str | None
    queued: int
    added: int
    eligible: int
    unserved: int
    unserved_best: float
    milliseconds: int


class RankingView(BaseModel):
    weights: dict[str, float]
    latest: Addition | None
    history: list[Addition]  # oldest first


@router.get("/scouting/ranking", response_model=RankingView, tags=["cache"])
def ranking(hq: Services, minutes: Annotated[int, Query(gt=0, le=7 * 24 * 60)] = 60) -> RankingView:
    """The waterline: the highest score among the market reads a probe could serve that the latest addition to the
    queue left out. Score: value x minutes unread / (1 + jumps to the nearest trading ship / `jump_half`)."""
    if hq.ranking is None:  # HQ_RANKED_READS=0
        return RankingView(weights={}, latest=None, history=[])
    rows = [Addition.model_validate(r) for r in hq.ranking.history.since(hq.clock.now() - timedelta(minutes=minutes))]
    return RankingView(weights=hq.ranking.weights.as_dict(), latest=rows[-1] if rows else None, history=rows)
