"""Every weight of the ranking, in one place (HQ reads overrides from `HQ_RANKING`, JSON)."""
from dataclasses import asdict, dataclass, fields
from typing import Any


@dataclass(frozen=True)
class RankWeights:
    jump_half: float = 5.0  # jumps from the nearest trading ship at which a market's score halves
    unreachable: int = 30  # jumps counted where no built way leads to a trading ship
    weight_floor: float = 0.025  # the queueing weight of a market nothing can be earned at (the best: 1, so 40x)
    weight_mid: float = 0.1  # the weight at `weight_mid_rank`: 1/10 of the best
    weight_mid_rank: float = 0.7  # the share of markets below the one with `weight_mid`
    never_weight: float = 0.2  # the least weight of a market never read, so those are not left behind
    base_hours: float = 12.0  # the base scores (and the stations) are worked out this often
    base_reach: int = 6  # jumps within which a base score looks for the other side of a trade
    station_fraction: float = 0.05  # of all markets, by base score: each gets a probe of its own
    station_bonus: float = 1.25  # a market already stationed counts this much more, so stations do not churn
    stations_pending: int = 100 # stations wanted and not yet filled at most: this spaces the probe purchases
    never_age: float = 10_000.0  # minutes a never-read market counts as old
    min_age: float = 1.0  # minutes: a market read since is not queued
    flight_half: float = 10.0  # minutes of flight at which a market is worth half to the probe choosing
    trading_cargo: int = 40  # the smallest hold that makes a ship a trading ship
    frequent_boost: float = 0.25  # the most a market our trading ships use counts more (0.25: 1.25x; 0: off)
    frequent_hours: float = 6.0  # how far back their trades are counted
    frequent_visits: float = 3.0  # visits in that time that earn the whole boost (fewer: in proportion)
    frequent_gap: float = 10.0  # minutes: one ship's trades at a market closer than this are one visit
    rate_per_minute: int = 120  # the API's sustained limit
    queue_factor: int = 3  # reads queued at most: this many minutes of the limit

    @property
    def queue_limit(self) -> int:
        return self.queue_factor * self.rate_per_minute

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "RankWeights":
        if unknown := sorted(set(values) - {f.name for f in fields(cls)}):
            raise ValueError(f"unknown ranking weights {unknown}")
        found = cls(**values)
        if min(found.jump_half, found.flight_half, found.base_hours) <= 0:
            raise ValueError("ranking: jump_half, flight_half and base_hours must be positive")
        if not (0 < found.weight_floor <= found.weight_mid <= 1 and 0 < found.weight_mid_rank < 1
                and found.never_weight > 0):
            raise ValueError("ranking: 0 < weight_floor <= weight_mid <= 1, 0 < weight_mid_rank < 1 and "
                             "never_weight > 0")
        if min(found.frequent_hours, found.frequent_visits) <= 0 or min(found.frequent_boost, found.frequent_gap) < 0:
            raise ValueError("ranking: frequent_hours and frequent_visits must be positive, frequent_boost and "
                             "frequent_gap not negative")
        return found
