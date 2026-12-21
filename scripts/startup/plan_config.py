"""The PLAN phase's settings (a base of `StartupConfig`, so `--config` JSON sets them like any field)."""
from dataclasses import dataclass

from scripts.startup.freeze_config import FreezeThresholds


@dataclass(frozen=True)
class PlanSettings(FreezeThresholds):
    """`plan_wait` (guess): seconds PLAN waits for every material's maker to be known before building the plan with
    the makers it has (markets are only listed once a probe or scout has read them)."""
    plan_wait: float = 1800.0
    gate_hours: float = 24.0  # the gate is to be complete this long after the plan (user decision: under 24 h)
    gate_pause_supply: str = "LIMITED"  # buying a material waits while its maker's supply is at or below this ...
    # ... unless the gate is behind the linear schedule to `gate_hours`: the brake is for price, never for the deadline
    gate_behind_slack: float = 0.1  # ... by more than this share of a material's units (guess)
