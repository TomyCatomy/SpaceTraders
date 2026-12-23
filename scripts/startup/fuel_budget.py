"""The startup run's fuel budget: money no funding request can draw from (no routes), filled before the trading budget.
Refuels and FUEL bought into the hold never ask the budget, so they are what may spend it. HQ keeps the budget."""
from scripts.startup.api import HqClient

NAME = "fuel"
FUNDING = 10  # filled before the trading budget (funding 1)


async def keep_fuel_budget(hq: HqClient, target: int) -> None:
    """Define the fuel budget at `target` credits, or remove it (0)."""
    if target > 0:
        await hq.set_budget(NAME, {"target": target, "funding": FUNDING})
    else:
        await hq.remove_budget(NAME)
