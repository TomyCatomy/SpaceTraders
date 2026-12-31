"""What the expand script decides with: measuring windows and estimates; no cap on how far it goes."""
from dataclasses import asdict, dataclass, field, fields
from typing import Any

from scripts.common.command import CommandSettings
from scripts.common.fuel_budget import FuelSettings
from scripts.common.haul import HaulConfig
from scripts.common.stop_threshold import UsageSettings
from scripts.expand.growth_settings import GrowthSettings
from scripts.expand.tier_settings import TierSettings

# Keys of the removed pause rules and system cap: a run's old --config still loads.
RETIRED = ("reserve_seconds", "require_earning", "max_systems", "trader_estimate", "trade", "haul", "freighters",
           "explore_floor", "explore_share", "explore_while_buying", "cut_window")


@dataclass(frozen=True)
class ExpandConfig(CommandSettings, UsageSettings, GrowthSettings, FuelSettings):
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
    # Small traders are bought only until the first freighter (rule 2, markets/shuttle.py); later they are only sold,
    # as they spend most of the request budget (growth/shed.py). False: none bought.
    buy_traders: bool = True
    trader_type: str = "SHIP_LIGHT_SHUTTLE"  # the small trader `buy_traders` buys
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

    freighter_type: str = "SHIP_BULK_FREIGHTER"
    freighter_cargo: int = 490  # its spec, to judge a system before we own one
    freighter_fuel: int = 4_000
    freighter_speed: int = 60
    freighter_max_price: int = 6_000_000  # live: 4.0-5.1M
    haul_config: dict[str, Any] = field(default_factory=dict)  # HaulConfig fields to override
    # Refresh tiers and the claim rule (tiers/): TierSettings fields to override; `tiers.json` beside the report goes
    # over these and is read every tick.
    tiers: dict[str, Any] = field(default_factory=dict)

    release_idle: bool = True  # a pool member with no sale for `idle_seconds` leaves it (markets/stale.py)
    idle_seconds: float = 1800.0  # ... a small trader without a sale this long counts as idle
    idle_block_seconds: float = 3600.0  # ... and its system gets no ship in its place this long

    # After the first freighter, new systems are claimed only while trading has dropped (claims.py, claim_check.py).
    pause_claims: bool = True  # False: always claim
    claim_window: float = 7200.0  # the completed trades' profit of this long ...
    claim_drop: float = 0.4  # ... this far below the run's best such window lets systems be claimed
    claim_interval: float = 3600.0  # seconds between two such looks
    claim_min_hours: float = 12.0  # no claims this close to the reset
    claim_backlog_rate: float = 100_000.0  # credits/h of a route that makes a system without a ship wait for one
    claim_spare: int = 5  # waiting systems beyond the idle traders whose markets are kept fresh (tiers/)

    route_reads: int = 3  # systems whose routes are listed each tick (markets/values.py) ...
    route_age: float = 1800.0  # ... and again once that old

    scrap_extractors: bool = True  # after the gate: end extraction and scrap the mining drones and surveyors
    command_choice: bool = False  # pick contracts or trading for the command ship (command.py); off: no contracts

    def haul_settings(self) -> HaulConfig:
        return HaulConfig.from_dict({"max_ships": 1_000, **self.haul_config, "enabled": True})

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, values: dict[str, Any]) -> "ExpandConfig":
        values = {k: v for k, v in values.items() if k not in RETIRED}
        unknown = sorted(set(values) - {f.name for f in fields(cls)})
        if unknown:
            raise ValueError(f"unknown config keys {unknown}")
        config = cls(**values)
        config.haul_settings()  # a bad `haul_config` fails the start, not the hauling
        TierSettings.from_dict(config.tiers)
        return config
