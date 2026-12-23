"""Collecting ledger entries, each with a unique key."""
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from scripts.ui_demo.world import AGENT, HOME


@dataclass
class Book:
    rng: random.Random
    start: datetime
    end: datetime
    entries: list[dict] = field(default_factory=list)

    def add(self, at: datetime, kind: str, amount: int, ship: str, operation: str | None, actor_kind: str,
            good: str, units: int, waypoint: str | None) -> None:
        if not self.start <= at <= self.end:
            return
        self.entries.append({"key": f"demo:{len(self.entries)}", "at": at, "kind": kind, "amount": amount,
                             "ship": f"{AGENT}-{ship}", "good": good, "units": units,
                             "waypoint": waypoint and f"{HOME}-{waypoint}", "actor_id": operation,
                             "actor_kind": actor_kind,
                             "operation_id": operation})

    def ago(self, hours: float) -> datetime:
        return self.end - timedelta(hours=hours)
