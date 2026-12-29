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

    best_interval: float | None = Field(None, gt=0, le=7 * 24 * 60,
                                        description="minutes: the best market's read target and every market's floor")
    median_interval: float | None = Field(None, gt=0, le=7 * 24 * 60,
                                          description="minutes: the median earning market's read target")
    stations_pending: int | None = Field(None, ge=0, le=1000,
                                         description="stations wanted and unfilled at once; 0: fill no more")
    frequent_boost: float | None = Field(None, ge=0, le=10, description="most a much used market counts more; 0: off")
    frequent_hours: float | None = Field(None, gt=0, le=168, description="how far back trades are counted")
    frequent_visits: float | None = Field(None, gt=0, description="visits that earn the whole boost")
    frequent_gap: float | None = Field(None, ge=0, description="minutes within which a ship's trades are one visit")
    reads_per_day: float | None = Field(None, ge=0, le=1_000_000,
                                        description="reads a day the learned targets are solved for; 0: off")
    learned_share: float | None = Field(None, ge=0, le=1, description="share of systems on the learned targets")
    learned_floor: float | None = Field(None, gt=0, le=24 * 60, description="minutes: shortest learned target")


class RankingView(BaseModel):
    weights: dict[str, float]
    latest: Addition | None
    history: list[Addition]  # oldest first


@router.get("/scouting/ranking", response_model=RankingView, tags=["cache"])
def ranking(hq: Services, minutes: Annotated[int, Query(gt=0, le=7 * 24 * 60)] = 60) -> RankingView:
    """A market's score is minutes unread / its read target (`best_interval` .. by the rank of its base score, the
    median earning market `median_interval`), and only reads due (1 or more) are counted (`eligible`, `unserved`).
    The waterline is the highest score among the due reads a probe could serve that the latest addition to the queue
    left out (0: none left)."""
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
