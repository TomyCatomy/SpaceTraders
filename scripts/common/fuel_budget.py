"""The fuel budget: money no funding request can draw from (no routes), filled before the trading budget: an amount for
every ship the agent owns, but never more than MAX_SHARE of the credits (held back whole, it left a poor agent's
traders nothing to buy with, so it never got richer). Refuels and FUEL bought into the hold never ask the budget, so
they are what may spend it. HQ keeps the budget; the startup run keeps it up to date, after the gate the expand run."""
from scripts.common.api import HqClient

NAME = "fuel"
FUNDING = 10  # filled before the trading budget (funding 3)
MAX_SHARE = 0.25


async def keep_fuel_budget(hq: HqClient, per_ship: int, ships: int, credits: int) -> None:
    """Define the fuel budget at `per_ship` credits times `ships` (at most MAX_SHARE of `credits`), or remove it
    (0)."""
    target = min(per_ship * ships, int(credits * MAX_SHARE))
    if target > 0:
        await hq.set_budget(NAME, {"target": target, "funding": FUNDING})
    else:
        await hq.remove_budget(NAME)
