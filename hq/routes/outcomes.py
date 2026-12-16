"""The opportunity log: what each opportunity we took was expected to make, and what the ledger says it made."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel

from hq.deps import Cache, Services
from runtime.outcomes import OutcomeView, Summary, summarize

router = APIRouter(tags=["opportunities"])


class Outcomes(BaseModel):
    rows: list[OutcomeView]  # newest first; an open one shows its actual so far
    summary: list[Summary]  # per kind over the rows returned
    cut: bool  # more rows matched than `limit`


@router.get("/opportunities/outcomes", response_model=Outcomes)
def get_outcomes(hq: Services, cache: Cache, kind: str | None = None, operation_id: str | None = None,
                 since: Annotated[datetime | None, Query(description="started from this time on")] = None,
                 hours: Annotated[float | None, Query(gt=0, description="started in the last this many hours")] = None,
                 limit: Annotated[int, Query(gt=0, le=5000)] = 200) -> Outcomes:
    """Materialized opportunities (kind: trade, contract, supply_market, extraction, gate, purchase) with the
    expected profit and the estimate's `source`, and the actual from the ledger for the operation (`error_pct`
    against the expected one). `summary`: count, expected and actual sums (rows with an estimate) and the mean error
    of the finished ones, per kind. Trade rounds are one row each; the other kinds one per operation (a purchase: per
    ship, judged after its payback window)."""
    now = hq.clock.now()
    rows = cache.outcomes(now, kind, since or (None if hours is None else now - timedelta(hours=hours)),
                          operation_id, limit + 1)
    return Outcomes(rows=rows[:limit], summary=summarize(rows[:limit]), cut=len(rows) > limit)
