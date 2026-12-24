"""What the expand script decides with: measuring windows and estimates; no cap on how far it goes."""
from dataclasses import asdict, dataclass, fields
from typing import Any

from scripts.common.command import CommandSettings
from scripts.common.stop_threshold import UsageSettings

# Keys of the removed pause rules and system cap: a run's old --config still loads.
RETIRED = ("reserve_seconds", "require_earning", "max_systems", "trader_estimate")


@dataclass(frozen=True)
class ExpandConfig(CommandSettings, UsageSettings):
    long_window: float = 21600.0  # ... and over this long, if that shows more (contracts pay late)
    rate_window: float = 3600.0  # seconds of ledger the earning rate is measured over
    probe_estimate: int = 25_000  # only while no probe price is cached (live: 23,000-27,000)
    antimatter_estimate: int = 5_000  # only while the ledger holds no jump (live: about 5,057)
    max_probe_price: int | None = None  # None: explore's own outlier rule
    probe_time_value: float = 30.0  # credits a second sooner at its system is worth when choosing where to buy a probe
    max_depth: int = 1_000  # jumps from home; explore's default of 6 would be a cap
    max_probes: int = 5  # probes per order: small, so other yards buy in parallel
    reread_age: float = 3600.0  # the age an explored market's prices may reach
    settle_seconds: float = 900.0  # nothing left to do for this long (3 explore polls): everything reachable is read
    retry_seconds: float = 600.0  # before a start or a read is tried again
    tick_seconds: float = 60.0
    sample_every: float = 600.0  # a credits sample in the report this often
    survey_every: float = 1800.0  # what the systems hold is read again this often
    rescan_seconds: float = 600.0  # the dispatcher's rescan period, if the database has no dispatcher yet
    trade: bool = True  # trade inside every system with markets (markets/)
    trader_type: str = "SHIP_LIGHT_SHUTTLE"  # what is bought to trade: the best cargo per credit seen live
    trader_cargo: int = 40  # the route quote's ship while we own no hauler to copy it from
    trader_fuel: int = 300
    trader_speed: int = 9
    price_age: float = 3600.0  # seconds a market price may be old to count in a system's best route
    jump_hours: float = 0.25  # a jump and its cooldown, taken off a new ship's earning time

    # Sizing from current prices (markets/depth.py, markets/resize.py) and moving idle haulers without churn.
    price_step: float = 0.05  # a price moves this much a tradeVolume traded (the planner's assumption)
    recovery_seconds: float = 3600.0  # a traded route is taken to recover in this long (a guess)
    shrink_seconds: float = 1800.0  # a pool keeps its ships until it has had too many for this long, then drops one
    move_stay_hours: float = 2.0  # a jumped ship must pay within this stay ...
    move_margin: float = 3.0  # ... this many times what its jumps cost
    min_dwell: float = 3600.0  # seconds a jumped ship stays before it is jumped again

    scrap_extractors: bool = True  # after the gate: end extraction and scrap the mining drones and surveyors
    command_choice: bool = True  # pick contracts or trading for the command ship (command.py)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "ExpandConfig":
        values = {k: v for k, v in values.items() if k not in RETIRED}
        unknown = sorted(set(values) - {f.name for f in fields(cls)})
        if unknown:
            raise ValueError(f"unknown config keys {unknown}")
        return cls(**values)
