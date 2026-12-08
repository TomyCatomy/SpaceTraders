"""`UsageKey` and `UsageStats`: one minute's aggregate of one kind of request (pure, no database)."""
from dataclasses import dataclass, fields
from datetime import datetime
from typing import NamedTuple

from client.scheduler import RequestRecord

WAIT_BOUNDS = (1.0, 10.0, 60.0)  # seconds; the wait_1s / wait_10s / wait_60s columns


class UsageKey(NamedTuple):
    minute: datetime
    endpoint: str
    method: str
    priority: int
    source: str
    status_class: str


def status_class(status: int | None) -> str:
    """429 is its own class (rate limited); None (no response) is `error`."""
    if status is None:
        return "error"
    return "429" if status == 429 else f"{status // 100}xx"


def key_of(record: RequestRecord) -> UsageKey:
    minute = record.at.replace(second=0, microsecond=0)
    return UsageKey(minute, record.endpoint, record.method, int(record.priority), record.source or "",
                    status_class(record.status))


@dataclass
class UsageStats:
    count: int = 0
    latency_sum: float = 0.0
    latency_max: float = 0.0
    wait_sum: float = 0.0
    wait_max: float = 0.0
    wait_1s: int = 0
    wait_10s: int = 0
    wait_60s: int = 0

    def add(self, record: RequestRecord) -> None:
        self.merge(UsageStats(1, record.latency, record.latency, record.queue_wait, record.queue_wait,
                              *(int(record.queue_wait <= bound) for bound in WAIT_BOUNDS)))

    def merge(self, other: "UsageStats") -> None:
        for f in fields(self):
            mine, theirs = getattr(self, f.name), getattr(other, f.name)
            setattr(self, f.name, max(mine, theirs) if f.name.endswith("_max") else mine + theirs)

    @classmethod
    def of_row(cls, row) -> "UsageStats":
        return cls(**{f.name: getattr(row, f.name) or 0 for f in fields(cls)})

    def to_row(self, row) -> None:
        for f in fields(self):
            setattr(row, f.name, getattr(self, f.name))
