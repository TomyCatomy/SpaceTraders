"""
Process-wide API request scheduler.

SpaceTraders rate limits per IP address (`X-RateLimit-Type: IP Address`), so every agent and actor in a process must
share one scheduler. Callers submit a request and await its response; a single dispatcher task sends the
highest-priority waiting request each time a rate-limit token is free. The choice is made when a slot opens, not when
the request is queued, so urgent work can overtake queued background work and cancelled callers cost nothing.
Observers (`add_observer`) get a `RequestRecord` of every attempt sent (records.py), e.g. to record usage.
"""
from client.scheduler.api_scheduler import ApiScheduler
from client.scheduler.bucket import TokenBucket
from client.scheduler.limits import parse_rate_limit
from client.scheduler.priority import Priority, request_listener, request_priority, request_source
from client.scheduler.records import RequestObserver, RequestRecord, endpoint_template

__all__ = [
    "ApiScheduler", "Priority", "RequestObserver", "RequestRecord", "TokenBucket", "endpoint_template",
    "parse_rate_limit", "request_listener", "request_priority", "request_source",
]
