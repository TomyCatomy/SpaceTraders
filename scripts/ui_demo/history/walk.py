"""A good's past prices relative to now: a mean-reverting random walk, read at irregular times, with trade shocks."""
import math
import random
from datetime import datetime, timedelta

SPAN = timedelta(hours=48)
REVERSION_HOURS = 7.0  # how fast a price is pulled back to its mean
VOLATILITY = 0.09  # the walk's standard deviation around the mean
RECOVERY_HOURS = 2.5  # how fast a price recovers after we traded into it
TRADED = {"EXPORT": 1, "IMPORT": -1}  # our buying lifts an export's price, our selling depresses an import's


def walk(rng: random.Random, type: str, now: datetime) -> list[tuple[datetime, float]]:
    """(time, factor of the current price), newest first; the factor tends to 1 at `now`. An Ornstein-Uhlenbeck
    walk looks the same backwards, so it is drawn from now into the past."""
    shocks = _shocks(rng, type, now)
    mean = rng.uniform(-0.05, 0.05)
    out, at, value = [], now, 0.0
    while at > now - SPAN:
        gap = timedelta(minutes=min(95.0, 4 + rng.expovariate(1 / 17)))
        at -= gap
        keep = math.exp(-gap.total_seconds() / 3600 / REVERSION_HOURS)
        value = mean + (value - mean) * keep + rng.gauss(0, VOLATILITY * math.sqrt(1 - keep * keep))
        out.append((at, (1 + value) * _shocked(shocks, at)))
    return out


def _shocks(rng: random.Random, type: str, now: datetime) -> list[tuple[datetime, float]]:
    """When we traded the good (not in the last 6 hours, so it has recovered by now) and how far it moved."""
    if type not in TRADED or rng.random() < 0.45:
        return []
    return [(now - timedelta(hours=rng.uniform(6, 46)), TRADED[type] * rng.uniform(0.09, 0.24))
            for _ in range(rng.randint(1, 3))]


def _shocked(shocks: list[tuple[datetime, float]], at: datetime) -> float:
    factor = 1.0
    for when, size in shocks:
        if at >= when:
            factor += size * math.exp(-(at - when).total_seconds() / 3600 / RECOVERY_HOURS)
    return factor
