"""Our API request usage, recorded across restarts (runtime/api_usage/): per minute, per endpoint, and a summary."""
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from hq.deps import Services
from hq.usage_schemas import EndpointView, MinuteView, RequestSeries, UsageGroupView, UsageSummaryView
from runtime.api_usage import (
    RATE_LIMIT,
    ApiUsageReader,
    UsageGroup,
    by_endpoint,
    minute_series,
    usage_summary,
)

router = APIRouter()

Minutes = Annotated[int, Query(gt=0, le=60 * 24 * 31, description="the window: the last this many minutes")]


def get_usage(hq: Services) -> ApiUsageReader:
    if hq.api_usage is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "request usage is not recorded")
    return hq.api_usage


Usage = Annotated[ApiUsageReader, Depends(get_usage)]


def _window(hq: Services, minutes: int) -> tuple[datetime, datetime]:
    now = hq.clock.now()
    return now - timedelta(minutes=minutes - 1), now  # `minutes` points, the current (partial) minute last


@router.get("/requests", response_model=RequestSeries, tags=["requests"])
def requests_series(hq: Services, usage: Usage, minutes: Minutes = 60) -> RequestSeries:
    """Requests sent per minute over the window, with 429s, errors, latency and time queued in the scheduler."""
    since, until = _window(hq, minutes)
    rows = usage.rows(since, until)
    total = UsageGroup()
    for key, stats in rows:
        total.add(key, stats)
    return RequestSeries(since=since, until=until, total=UsageGroupView.model_validate(total),
                         minutes=[MinuteView.model_validate(p) for p in minute_series(rows, since, until)])


@router.get("/requests/endpoints", response_model=list[EndpointView], tags=["requests"])
def requests_by_endpoint(hq: Services, usage: Usage, minutes: Minutes = 60,
                         source: str | None = None) -> list[EndpointView]:
    """Requests per endpoint template and method, most first; `source`: only those of one actor kind."""
    since, until = _window(hq, minutes)
    rows = [(k, s) for k, s in usage.rows(since, until) if source is None or k.source == source]
    return [EndpointView.model_validate(e) for e in by_endpoint(rows)]


@router.get("/requests/summary", response_model=UsageSummaryView, tags=["requests"])
def requests_summary(hq: Services, usage: Usage, minutes: Minutes = 60,
                     rate_limit: Annotated[float, Query(gt=0)] = RATE_LIMIT) -> UsageSummaryView:
    """Requests per minute (average and peak) against the sustained limit (`rate_limit` per second), by priority,
    by source (actor kind) and by status, and how long requests queued."""
    since, until = _window(hq, minutes)
    return UsageSummaryView.model_validate(usage_summary(usage.rows(since, until), since, until, rate_limit))
