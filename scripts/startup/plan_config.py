"""The PLAN phase's settings (a base of `StartupConfig`, so `--config` JSON sets them like any field)."""
from dataclasses import dataclass

from scripts.startup.freeze_config import FreezeThresholds


@dataclass(frozen=True)
class PlanSettings(FreezeThresholds):
    """`plan_wait` (guess): seconds PLAN waits for every material's maker to be known before building the plan with
    the makers it has (markets are only listed once a probe or scout has read them)."""
    plan_wait: float = 1800.0
    mine_sites: int = 2  # mining sites the extraction may run to yield every raw good the plan wants
    # A site farther than this flight from its nearest fuel station, for a ship that would work it, is not used; getting
    # there the first time (from a shipyard hours away) may take `site_relocation_max`
    site_flight_max: int = 3600  # s
    site_relocation_max: int = 8100  # s (about 2 h)
    gate_hours: float = 24.0  # the gate is to be complete this long after the plan (user decision: under 24 h)
    gate_pause_supply: str = "LIMITED"  # buying a material waits while its maker's supply is at or below this ...
    # ... unless the gate is behind the x^1.7 schedule to `gate_hours`: the brake is for price, never for the deadline
    gate_behind_slack: float = 0.1  # ... by more than this share of a material's units (guess)
    # Surplus: with this many credits the brake is off and the gate is bought whenever a unit costs at most a multiple
    # of its resting price, never taking the credits below `gate_surplus` (0: never). The material with the most units
    # left is the bottleneck and gets the higher multiple. From one test-server run: a lot of 20 raises the price
    # about 9 % and it recovers about a third of the way back per hour, so the multiple sets the buying speed.
    gate_surplus: int = 1_000_000
    gate_surplus_multiple: float = 3.0
    gate_surplus_ahead: float = 1.75
    gate_surplus_buyers: int = 4  # pool ships the gate may borrow then: with 2, one material took both
    surplus_traders: int = 2  # cargo ships the trade pool gets on top of `trade_ships` once there is a surplus

    # Feeding the makers (guesses, to re-set from the first run's data): one `supply_market` operation per
    # (market, input), of `feed_window` seconds' worth of the material's schedule (at most `feed_units_max` units,
    # never a burst), started again `feed_retry` seconds after the last start; bought inputs may lose
    # `feed_loss_per_unit` each and `feed_total_loss` per feed; `feed_borrow` pool ships may buy for it.
    feed_window: float = 3600.0
    feed_units_max: int = 40
    feed_retry: float = 600.0
    feed_haulers: int = 4  # SHIP_LIGHT_SHUTTLE bought to command the feeds (a guess): that many run at once
    feed_loss_per_unit: int = 200
    feed_total_loss: int = 30_000
    feed_borrow: int = 1
    # Once, with a surplus: no feeds for one gate material's maker this long, to measure what feeding does (0: never)
    feed_test_seconds: float = 7200.0

    watch_max: int = 2  # probes parked at the gate makers' markets (their supply level and prices are read there)
    data_every: float = 600.0  # seconds between rows of the gate data log (progress.data)
    next_hooks: bool = False  # in EARN: record the gate's connections and the shipyards beyond them (a decision only)
