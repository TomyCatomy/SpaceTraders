"""
API request usage, recorded persistently: how many requests we send, when, to which endpoints, from which actors,
and how close that is to the rate limit. It survives restarts and cache rebuilds (runtime schema, `api_usage`).

    recorder = ApiUsageRecorder(store.engine)       # creates the table if missing
    scheduler.add_observer(recorder)                 # every sent attempt -> an in-memory per-minute counter
    async with recorder.running():                   # flush every 60 s, and on exit
        ...
    reader = ApiUsageReader(store.engine, recorder)  # stored minutes + unflushed ones
    usage_summary(reader.rows(since), since, now)    # minute_series / by_endpoint likewise

One row per (minute, endpoint template, method, priority, source = top-level actor kind, status class: 2xx / 4xx /
429 / 5xx / error) with the count, latency and queue-wait sums and maxima, and queue-wait buckets (<= 1 / 10 / 60 s).
The client side (client/scheduler/records.py: `RequestRecord`, `endpoint_template`) knows nothing of this package.
"""
from runtime.api_usage.reader import ApiUsageReader, UsageRows, UsageTotals
from runtime.api_usage.recorder import FLUSH_SECONDS, ApiUsageRecorder
from runtime.api_usage.stats import WAIT_BOUNDS, UsageKey, UsageStats, key_of, status_class
from runtime.api_usage.summary import RATE_LIMIT, UsageSummary, usage_summary, wait_p95
from runtime.api_usage.table import ApiUsageRow
from runtime.api_usage.views import EndpointUsage, MinutePoint, UsageGroup, by_endpoint, minute_series

__all__ = [
    "FLUSH_SECONDS", "RATE_LIMIT", "WAIT_BOUNDS", "ApiUsageReader", "ApiUsageRecorder", "ApiUsageRow",
    "EndpointUsage", "MinutePoint", "UsageGroup", "UsageKey", "UsageRows", "UsageStats", "UsageSummary",
    "UsageTotals", "by_endpoint", "key_of", "minute_series", "status_class", "usage_summary", "wait_p95",
]
