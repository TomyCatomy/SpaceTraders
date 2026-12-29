"""The fuel budget: money no funding request can draw from (no routes), filled before the trading budget: an amount for
every ship the agent owns. Refuels and FUEL bought into the hold never ask the budget, so they are what may spend it.
HQ keeps the budget; the startup run keeps it up to date, after the gate the expand run."""
from scripts.common.api import HqClient

NAME = "fuel"
FUNDING = 10  # filled before the trading budget (funding 3)


async def keep_fuel_budget(hq: HqClient, per_ship: int, ships: int) -> None:
    """Define the fuel budget at `per_ship` credits times `ships`, or remove it (0)."""
    target = per_ship * ships
    if target > 0:
        await hq.set_budget(NAME, {"target": target, "funding": FUNDING})
    else:
        await hq.remove_budget(NAME)
