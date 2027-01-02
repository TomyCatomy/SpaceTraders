"""The gate's deadline schedule (pure): what is due, what is behind, and when a maker's supply counts as low."""
from datetime import datetime

from scripts.startup.plan.build import SUPPLY_ORDER
from scripts.startup.plan.model import GatePlan, MaterialPlan


def elapsed_hours(plan: GatePlan, now: datetime) -> float:
    return max(0.0, (now - plan.built_at).total_seconds() / 3600)


def due(material: MaterialPlan, plan: GatePlan, now: datetime, hours: float) -> int:
    """Units that may still be missing now if the gate is to be done `hours` after the plan: the share bought by
    then is x^1.7 of the time share x in [0, 1] (slower at first, while the makers' supply and our income build up)."""
    return round(material.units * (1 - min(1.0, elapsed_hours(plan, now) / hours) ** 1.7))


def behind(material: MaterialPlan, remaining: int, plan: GatePlan, now: datetime, hours: float,
           slack: float = 0.0) -> bool:
    """More is missing than the schedule allows plus `slack` (a share of the material's units)."""
    return remaining > due(material, plan, now, hours) + slack * material.units


def rate(remaining: int, plan: GatePlan, now: datetime, hours: float) -> float:
    """Units per hour still needed to meet the deadline (at least one hour is assumed left)."""
    return remaining / max(1.0, hours - elapsed_hours(plan, now))


def low(supply: str | None, pause_at: str) -> bool:
    """The maker's supply is known and at or below `pause_at`."""
    return supply in SUPPLY_ORDER and SUPPLY_ORDER.index(supply) <= SUPPLY_ORDER.index(pause_at)
