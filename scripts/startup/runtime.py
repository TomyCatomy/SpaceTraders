"""What the controller works with: its client of HQ and the clock its timestamps come from."""
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from scripts.startup.api import HqClient


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass
class StartupRuntime:
    hq: HqClient
    clock: Clock
    agent_symbol: str
