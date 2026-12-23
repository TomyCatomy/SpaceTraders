"""How prices wander now: smooth seeded noise with each good's own, irregular rhythm (never periodic)."""
import math
import random
from datetime import datetime
from functools import lru_cache

SWING = 0.07  # the furthest a price strays from its base


def factor(waypoint: str, good: str, at: datetime) -> float:
    """1 + a value between random knots `_spacing` seconds apart, eased from one to the next."""
    key = f"{waypoint}:{good}"
    spacing = _spacing(key)
    knot, part = divmod(at.timestamp() / spacing, 1)
    low, high = _value(key, int(knot)), _value(key, int(knot) + 1)
    return 1 + SWING * (low + (high - low) * (1 - math.cos(math.pi * part)) / 2)


@lru_cache(maxsize=4096)
def _spacing(key: str) -> float:
    return random.Random(key).uniform(1100, 3200)


@lru_cache(maxsize=16384)
def _value(key: str, knot: int) -> float:
    return random.Random(f"{key}:{knot}").uniform(-1, 1)
