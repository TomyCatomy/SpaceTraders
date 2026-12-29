"""Every weight of the ranking, in one place (HQ reads overrides from `HQ_RANKING`, JSON)."""
import logging
from dataclasses import asdict, dataclass, fields
from typing import Any

# Settings of the weights before the target intervals: ignored, so an old HQ_RANKING or stored setting still loads.
RETIRED = frozenset({"weight_floor", "weight_mid", "weight_mid_rank", "never_weight", "min_age"})


@dataclass(frozen=True)
class RankWeights:
    jump_half: float = 5.0  # jumps from the nearest trading ship at which a market's score halves
    unreachable: int = 30  # jumps counted where no built way leads to a trading ship
    best_interval: float = 40.0  # minutes: the best market's read target, and no market is ranked more often
    median_interval: float = 180.0  # minutes: the read target of the median market something is earned at
    base_hours: float = 12.0  # the base scores (and the stations) are worked out this often
    base_reach: int = 6  # jumps within which a base score looks for the other side of a trade
    station_fraction: float = 0.05  # of all markets, by base score: each gets a probe of its own
    station_bonus: float = 1.25  # a market already stationed counts this much more, so stations do not churn
    stations_pending: int = 100 # stations wanted and not yet filled at most: this spaces the probe purchases
    never_age: float = 10_000.0  # minutes a never-read market counts as old
    flight_half: float = 10.0  # minutes of flight at which a market is worth half to the probe choosing
    trading_cargo: int = 40  # the smallest hold that makes a ship a trading ship
    frequent_boost: float = 0.25  # the most a market our trading ships use counts more (0.25: 1.25x; 0: off)
    frequent_hours: float = 6.0  # how far back their trades are counted
    frequent_visits: float = 3.0  # visits in that time that earn the whole boost (fewer: in proportion)
    frequent_gap: float = 10.0  # minutes: one ship's trades at a market closer than this are one visit
    rate_per_minute: int = 120  # the API's sustained limit
    queue_factor: int = 3  # reads queued at most: this many minutes of the limit
    reads_per_day: float = 0.0  # learned read targets (use.py): the reads a day they are solved for; 0: off
    learned_share: float = 1.0  # the share of systems on the learned targets (0.5: an A/B against the intervals)
    learned_floor: float = 45.0  # minutes: the shortest learned target

    @property
    def queue_limit(self) -> int:
        return self.queue_factor * self.rate_per_minute

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "RankWeights":
        if unknown := sorted(set(values) - {f.name for f in fields(cls)} - RETIRED):
            raise ValueError(f"unknown ranking weights {unknown}")
        if retired := sorted(RETIRED & set(values)):
            logging.getLogger("ranking").warning("ranking: %s no longer do anything", retired)
        found = cls(**{key: value for key, value in values.items() if key not in RETIRED})
        if min(found.jump_half, found.flight_half, found.base_hours) <= 0:
            raise ValueError("ranking: jump_half, flight_half and base_hours must be positive")
        if not 0 < found.best_interval <= found.median_interval:
            raise ValueError("ranking: 0 < best_interval <= median_interval")
        if min(found.frequent_hours, found.frequent_visits) <= 0 or min(found.frequent_boost, found.frequent_gap) < 0:
            raise ValueError("ranking: frequent_hours and frequent_visits must be positive, frequent_boost and "
                             "frequent_gap not negative")
        if found.reads_per_day < 0 or not 0 <= found.learned_share <= 1 or found.learned_floor <= 0:
            raise ValueError("ranking: reads_per_day must not be negative, 0 <= learned_share <= 1, learned_floor "
                             "positive")
        return found
