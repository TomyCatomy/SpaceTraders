"""The opportunity log of the finished operations: what was expected and what they made."""
import random
from datetime import datetime, timedelta

from runtime.cache import SqlFetchCache
from scripts.ui_demo.history.records import PAST
from scripts.ui_demo.world import AGENT


def seed_outcomes(cache: SqlFetchCache, now: datetime) -> None:
    rng = random.Random(3)
    for id, kind, _, _, ago, hours, status, _, _ in PAST:
        if kind in ("survey", "station"):
            continue
        started = now - timedelta(hours=ago)
        cache.note_outcome(f"demo:{id}", kind=kind, operation_id=id, at=started, ship=None,
                           expected=rng.randint(40, 220) * 1000, expected_per_hour=None, source="planner",
                           inputs=None)
        cache.close_outcome(f"demo:{id}", started + timedelta(hours=hours), status, None)
    for n in range(14):
        key, started = f"demo:round-{n}", now - timedelta(hours=20 - n * 1.3)
        expected = rng.randint(8, 60) * 1000
        cache.note_outcome(key, kind="trade", operation_id="h-trade-1", at=started, ship=f"{AGENT}-10",
                           expected=expected, expected_per_hour=None, source="planner", inputs=None)
        cache.close_outcome(key, started + timedelta(minutes=24), "done", round(expected * rng.uniform(0.7, 1.2)))
