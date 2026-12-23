"""Two hours of API requests per minute, as the usage recorder would have written them."""
import random
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from runtime.api_usage.table import ApiUsageRow
from runtime.store import StateStore

# endpoint, method, source (top-level actor kind), priority, mean requests per minute
TRAFFIC = [
    ("/my/ships/{ship}/navigate", "POST", "trade", 10, 1.6),
    ("/my/ships/{ship}/dock", "POST", "trade", 10, 2.1),
    ("/my/ships/{ship}/orbit", "POST", "extraction", 10, 2.4),
    ("/my/ships/{ship}/extract", "POST", "extraction", 10, 5.2),
    ("/my/ships/{ship}/siphon", "POST", "extraction", 10, 2.2),
    ("/my/ships/{ship}/sell", "POST", "trade", 10, 1.9),
    ("/my/ships/{ship}/transfer", "POST", "extraction", 10, 1.4),
    ("/my/ships/{ship}", "GET", "trade", 10, 2.0),
    ("/systems/{system}/waypoints/{waypoint}/market", "GET", "scout_probe", 30, 6.5),
    ("/my/ships/{ship}/purchase", "POST", "contract_plan", 10, 0.8),
    ("/my/ships/{ship}/purchase", "POST", "build_gate", 10, 0.5),
    ("/my/ships", "GET", "dispatcher", 10, 0.4),
    ("/my/agent", "GET", "dispatcher", 10, 0.3),
]


def seed_usage(store: StateStore, now: datetime) -> None:
    rng = random.Random(5)
    start = now.replace(second=0, microsecond=0)
    with Session(store.engine) as session, session.begin():
        for back in range(1, 121):
            busy = 1 + 0.35 * ((back // 17) % 3 - 1) + (0.6 if 40 < back < 52 else 0)
            for endpoint, method, source, priority, mean in TRAFFIC:
                count = int(mean * busy * rng.uniform(0.3, 1.7) + rng.random())
                if count:
                    session.add(_row(rng, start - timedelta(minutes=back), endpoint, method, source, priority,
                                     count, "2xx"))
            if rng.random() < (0.5 if 40 < back < 52 else 0.04):
                session.add(_row(rng, start - timedelta(minutes=back), "/my/ships/{ship}", "GET", "trade", 10,
                                 rng.randint(1, 3), rng.choice(["429", "429", "4xx"])))


def _row(rng, minute, endpoint, method, source, priority, count, status) -> ApiUsageRow:
    wait = rng.uniform(0.02, 0.6)
    slow = int(count * rng.uniform(0, 0.15))
    return ApiUsageRow(minute=minute, endpoint=endpoint, method=method, source=source, priority=priority,
                       status_class=status, count=count, latency_sum=count * rng.uniform(0.09, 0.2),
                       latency_max=rng.uniform(0.2, 0.9), wait_sum=count * wait, wait_max=wait * 4,
                       wait_1s=count - slow, wait_10s=count, wait_60s=count)
