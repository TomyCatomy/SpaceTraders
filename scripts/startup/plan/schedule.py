"""The gate's deadline schedule and the maker-supply brake (pure): what is due, what is behind, what to pause."""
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
    """The maker's supply is known and at or below the level where buying pauses."""
    return supply in SUPPLY_ORDER and SUPPLY_ORDER.index(supply) <= SUPPLY_ORDER.index(pause_at)


def paused(plan: GatePlan, needs: dict[str, int], supply: dict[str, str | None], now: datetime, hours: float,
           pause_at: str, slack: float = 0.0) -> dict[str, str]:
    """Good -> why buying it waits: its maker's supply is low and the gate is not behind its deadline (behind: the
    brake is off, the price caps alone hold)."""
    out = {}
    for material in plan.materials:
        remaining = needs.get(material.good)
        if remaining is not None and low(supply.get(material.good), pause_at) and not behind(
                material, remaining, plan, now, hours, slack):
            out[material.good] = f"{material.good}: maker supply {supply[material.good]}"
    return out
