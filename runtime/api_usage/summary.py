"""`usage_summary`: a window's request rate against the rate limit, by priority and source, and queue waits (pure)."""
from dataclasses import dataclass
from datetime import datetime

from runtime.api_usage.stats import WAIT_BOUNDS, UsageStats
from runtime.api_usage.views import UsageGroup, grouped

RATE_LIMIT = 2.0  # sustained requests per second the server allows per IP (plus a 30-request burst pool per 60 s)


@dataclass
class UsageSummary:
    since: datetime
    until: datetime
    span_minutes: float  # from the window's first request (or `since`, if later) to `until`; at least 1
    requests: int
    rate_limited: int
    errors: int
    per_minute_avg: float  # over span_minutes
    per_minute_peak: int
    peak_minute: datetime | None
    limit_per_minute: float  # rate_limit * 60
    limit_share_avg: float  # per_minute_avg / limit_per_minute
    limit_share_peak: float
    by_priority: dict[int, UsageGroup]
    by_source: dict[str, UsageGroup]  # "" for requests made outside actors
    by_status: dict[str, int]
    wait_avg: float
    wait_max: float
    wait_p95_at_most: float | None  # a bound in WAIT_BOUNDS that 95% of requests waited at most; None: above all


def usage_summary(rows, since: datetime, until: datetime, rate_limit: float = RATE_LIMIT) -> UsageSummary:
    total, minutes = UsageGroup(), grouped(rows, lambda k: k.minute)
    for key, stats in rows:
        total.add(key, stats)
    peak_minute, peak = max(minutes.items(), key=lambda m: m[1].requests, default=(None, UsageGroup()))
    start = max(since, min(minutes, default=since))
    span = max((until - start).total_seconds() / 60, 1.0)
    limit = rate_limit * 60
    avg = total.requests / span
    return UsageSummary(since, until, span, total.requests, total.rate_limited, total.errors, avg,
                        peak.requests, peak_minute, limit, avg / limit, peak.requests / limit,
                        grouped(rows, lambda k: k.priority), grouped(rows, lambda k: k.source),
                        {s: g.requests for s, g in grouped(rows, lambda k: k.status_class).items()},
                        total.wait_avg, total.wait_max, wait_p95(total.stats))


def wait_p95(stats: UsageStats) -> float | None:
    """The smallest of WAIT_BOUNDS that at least 95% of the requests waited no longer than."""
    counts = (stats.wait_1s, stats.wait_10s, stats.wait_60s)
    return next((bound for bound, n in zip(WAIT_BOUNDS, counts) if n >= 0.95 * stats.count), None)
