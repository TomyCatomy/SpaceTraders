"""Per-minute series and per-endpoint totals of usage rows (pure)."""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from runtime.api_usage.stats import UsageKey, UsageStats

_MINUTE = timedelta(minutes=1)
_ERRORS = ("4xx", "5xx", "error")


@dataclass
class UsageGroup:
    """Requests of one minute, endpoint, priority or source; latency and queue wait in seconds."""
    requests: int = 0
    rate_limited: int = 0  # answered 429
    errors: int = 0  # 4xx other than 429, 5xx, or no response
    latency_avg: float = 0.0
    latency_max: float = 0.0
    wait_avg: float = 0.0
    wait_max: float = 0.0
    stats: UsageStats = field(default_factory=UsageStats, repr=False)

    def add(self, key: UsageKey, stats: UsageStats) -> None:
        self.stats.merge(stats)
        self.rate_limited += stats.count if key.status_class == "429" else 0
        self.errors += stats.count if key.status_class in _ERRORS else 0
        s = self.stats
        self.requests, self.latency_max, self.wait_max = s.count, s.latency_max, s.wait_max
        self.latency_avg = s.latency_sum / s.count if s.count else 0.0
        self.wait_avg = s.wait_sum / s.count if s.count else 0.0


@dataclass
class MinutePoint(UsageGroup):
    minute: datetime | None = None
    by_priority: dict[int, int] = field(default_factory=dict)


@dataclass
class EndpointUsage(UsageGroup):
    endpoint: str = ""
    method: str = ""
    share: float = 0.0  # of all requests in the window


def grouped(rows, key, factory=lambda _name: UsageGroup()) -> dict:
    """`key(usage_key)` -> a group (`factory(that name)`, default a plain UsageGroup) over `rows`, which are
    (UsageKey, UsageStats) pairs."""
    groups: dict = {}
    for k, stats in rows:
        name = key(k)
        if name not in groups:
            groups[name] = factory(name)
        groups[name].add(k, stats)
    return groups


def minute_series(rows, since: datetime, until: datetime) -> list[MinutePoint]:
    """One point per minute from `since`'s minute to `until`'s, minutes without requests included (zeros)."""
    points: dict[datetime, MinutePoint] = {}
    minute = since.replace(second=0, microsecond=0)
    while minute <= until:
        points[minute] = MinutePoint(minute=minute)
        minute += _MINUTE
    for key, stats in rows:
        if (point := points.get(key.minute)) is not None:
            point.add(key, stats)
            point.by_priority[key.priority] = point.by_priority.get(key.priority, 0) + stats.count
    return list(points.values())


def by_endpoint(rows) -> list[EndpointUsage]:
    """Per (endpoint, method), most requests first."""
    groups = grouped(rows, lambda k: (k.endpoint, k.method),
                     lambda name: EndpointUsage(endpoint=name[0], method=name[1]))
    total = sum(g.requests for g in groups.values()) or 1
    for group in groups.values():
        group.share = group.requests / total
    return sorted(groups.values(), key=lambda u: (-u.requests, u.endpoint, u.method))

