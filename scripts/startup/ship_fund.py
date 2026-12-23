"""The ship fund: a budget only ship purchases draw from, filled right after the trading budget, so a wanted ship is
saved for and nothing else takes the money. It holds one ship's price at a time; HQ keeps the budget."""
import logging

from scripts.startup.actions import Action
from scripts.startup.api import HqClient, HqUnavailable
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

log = logging.getLogger("startup")
NAME = "ships"
PRIORITY = FUNDING = 1  # after the fuel budget (funding 10) and the trading budget (2)
MARGIN = 0.05  # a shipyard's price rises a little with every purchase there


def fund_body(target: int) -> dict:
    return {"target": target, "priority": PRIORITY, "funding": FUNDING, "routes": [{"kind": "SHIP"}]}


def fund_target(obs: Observation, progress: Progress, actions: list[Action]) -> int:
    """The price of the first ship the decisions want; unchanged while an order runs; else 0."""
    wanted = next((a.wants for a in actions if a.wants), 0)
    if wanted:
        return round(wanted * (1 + MARGIN))
    return progress.ship_fund if "buy_ships" in obs.running_kinds() else 0


async def keep_ship_fund(hq: HqClient, obs: Observation, progress: Progress, actions: list[Action]) -> None:
    """Define the fund for this tick, or remove it: before the decisions are applied, so an order finds its money. An
    HQ that does not answer is asked again next tick."""
    progress.ship_fund = fund_target(obs, progress, actions)
    try:
        if progress.ship_fund:
            await hq.set_budget(NAME, fund_body(progress.ship_fund))
        else:
            await hq.remove_budget(NAME)
    except HqUnavailable as error:
        log.warning("ship fund: %s", error)
