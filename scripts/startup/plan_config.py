"""The PLAN phase's settings (a base of `StartupConfig`, so `--config` JSON sets them like any field)."""
from dataclasses import dataclass

from scripts.startup.freeze_config import FreezeThresholds


@dataclass(frozen=True)
class PlanSettings(FreezeThresholds):
    """`plan_wait` (guess): seconds PLAN waits for every material's maker to be known before building the plan with
    the makers it has (markets are only listed once a probe or scout has read them)."""
    plan_wait: float = 1800.0
