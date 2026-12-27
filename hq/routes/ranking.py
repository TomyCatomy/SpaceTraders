"""The ranking of the probes' market reads (actors/market_rank/): the waterline and its history."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from actors.market_rank import RankWeights
from hq.deps import Services
from hq.errors import HQError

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


class LiveWeights(BaseModel):
    """The weights that can be set while HQ runs; one left out is HQ_RANKING's (or the default)."""
    model_config = ConfigDict(extra="forbid")

    weight_floor: float | None = Field(None, gt=0, le=1, description="weight of a market nothing is earned at")
    weight_mid: float | None = Field(None, gt=0, le=1, description="weight at weight_mid_rank (the best: 1)")
    weight_mid_rank: float | None = Field(None, gt=0, lt=1, description="share of markets below the mid one")
    never_weight: float | None = Field(None, gt=0, le=1, description="least weight of a never-read market")
    stations_pending: int | None = Field(None, ge=0, le=1000,
                                         description="stations wanted and unfilled at once; 0: fill no more")
    frequent_boost: float | None = Field(None, ge=0, le=10, description="most a much used market counts more; 0: off")
    frequent_hours: float | None = Field(None, gt=0, le=168, description="how far back trades are counted")
    frequent_visits: float | None = Field(None, gt=0, description="visits that earn the whole boost")
    frequent_gap: float | None = Field(None, ge=0, description="minutes within which a ship's trades are one visit")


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


@router.put("/scouting/ranking/settings", tags=["cache"])
def put_ranking_settings(hq: Services, body: LiveWeights) -> dict[str, float]:
    """Replace the weights set while running (kept across restarts; `{}` clears them), used from the next addition
    (within a minute). -> the weights now in force."""
    if hq.ranking is None:
        raise HQError(503, "market reads are not ranked (HQ_RANKED_READS=0)", "ranking_off")
    values = body.model_dump(exclude_none=True)
    try:
        RankWeights.from_dict({**hq.ranking.defaults.as_dict(), **values})
    except ValueError as error:
        raise HQError(422, str(error), "invalid_weights") from error
    hq.ranking.settings.replace(values)
    hq.ranking.reload()
    return hq.ranking.weights.as_dict()
