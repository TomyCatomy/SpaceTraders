"""The ship fund ("piggy bank"): a budget only ship purchases draw from, filled right after the trading budget, so a
wanted ship is saved for and nothing else takes the money. It holds one ship's price at a time; HQ keeps it."""
import logging

from scripts.common.api import HqClient, HqUnavailable

log = logging.getLogger("scripts")
NAME = "ships"
PRIORITY = 1
# Filled after the fuel budget (10) and the trading budget (3), and ahead of a budget set by hand (funding 1 unless
# given), whatever its name.
FUNDING = 2
MARGIN = 0.05  # a shipyard's price rises a little with every purchase there


def saving_for(price: int) -> int:
    """What the fund holds for a ship at about `price` (0: no ship wanted)."""
    return round(price * (1 + MARGIN))


def fund_body(target: int) -> dict:
    return {"target": target, "priority": PRIORITY, "funding": FUNDING, "routes": [{"kind": "SHIP"}]}


async def keep_fund(hq: HqClient, target: int) -> None:
    """Define the fund at `target`, or remove it (0): an HQ that does not answer is asked again next tick."""
    try:
        if target:
            await hq.set_budget(NAME, fund_body(target))
        else:
            await hq.remove_budget(NAME)
    except HqUnavailable as error:
        log.warning("ship fund: %s", error)
