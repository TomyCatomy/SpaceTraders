"""How fast freighters are bought (pure): so many an hour, spread evenly over it."""
from datetime import datetime, timedelta

from scripts.expand.config import ExpandConfig
from scripts.expand.growth_record import Order


def quota(owned: int, cfg: ExpandConfig) -> int:
    return max(cfg.buy_per_hour, int(cfg.buy_share * owned))


def left(orders: list[Order], owned: int, now: datetime, cfg: ExpandConfig) -> int:
    """Ships that may still be ordered in this hour."""
    hour = now - timedelta(hours=1)
    return quota(owned, cfg) - sum(len(o.systems) for o in orders if o.at > hour)


def recent_systems(orders: list[Order], owned: int, now: datetime, cfg: ExpandConfig) -> list[str]:
    """The systems of orders too young for the next one to follow (empty: one is due anywhere)."""
    since = now - timedelta(seconds=3600 / quota(owned, cfg))
    return [s for o in orders if o.at > since for s in o.systems]
