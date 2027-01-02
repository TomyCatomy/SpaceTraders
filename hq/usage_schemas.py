"""Response models of the API scheduler (/health) and the request-usage routes (`/requests*`, runtime/api_usage/).
Times in seconds."""
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class _FromAttributes(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # built from the runtime's dataclasses


class UsageGroupView(_FromAttributes):
    requests: int
    rate_limited: int  # answered 429
    errors: int  # other 4xx, 5xx, or no response at all
    latency_avg: float
    latency_max: float
    wait_avg: float  # queued in our scheduler before sending
    wait_max: float


class MinuteView(UsageGroupView):
    minute: datetime
    by_priority: dict[int, int]  # requests per priority (0 critical, 5 ahead .. 30 background)


class RequestSeries(BaseModel):
    since: datetime
    until: datetime
    total: UsageGroupView
    minutes: list[MinuteView]  # one per minute, oldest first, minutes without requests included


class EndpointView(UsageGroupView):
    endpoint: str  # the path template, e.g. /my/ships/{ship}/navigate
    method: str
    share: float  # of the window's requests


class UsageSummaryView(_FromAttributes):
    since: datetime
    until: datetime
    span_minutes: float  # from the window's first recorded request (or `since`) to now
    requests: int
    rate_limited: int
    errors: int
    per_minute_avg: float
    per_minute_peak: int
    peak_minute: datetime | None
    limit_per_minute: float  # the sustained limit (rate_limit * 60); the burst pool adds 30 per 60 s on top
    limit_share_avg: float  # per_minute_avg / limit_per_minute
    limit_share_peak: float
    by_priority: dict[int, UsageGroupView]
    by_source: dict[str, UsageGroupView]  # the top-level actor kind; "" for requests outside actors
    by_status: dict[str, int]  # 2xx, 4xx, 429, 5xx, error
    wait_avg: float
    wait_max: float
    wait_p95_at_most: float | None  # 1, 10 or 60: 95% of requests waited at most that long; None: longer


class UsageTotalsView(_FromAttributes):
    """Every request recorded in this database, across restarts."""
    requests: int
    rate_limited: int
    first_minute: datetime | None
    last_minute: datetime | None


class SchedulerView(BaseModel):
    queued: int
    queued_by_priority: dict[int, int]
    in_flight: int
    sent: int  # since this process started
    rate_limited: int
    oldest_wait_seconds: float
    paused_until: datetime | None
    pool_tokens: float
    recorded: UsageTotalsView | None = None  # every request recorded in the database, across restarts
