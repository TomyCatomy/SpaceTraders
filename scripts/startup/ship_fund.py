"""The startup run's ship fund (`common/earning/ship_fund.py`): which ship it saves for."""
from scripts.common.api import HqClient
from scripts.common.earning.ship_fund import NAME, fund_body, keep_fund, saving_for
from scripts.startup.actions import Action
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

__all__ = ["NAME", "fund_body", "fund_target", "keep_ship_fund"]


def fund_target(obs: Observation, progress: Progress, actions: list[Action]) -> int:
    """The price of the first ship the decisions want; unchanged while an order runs; else 0."""
    wanted = next((a.wants for a in actions if a.wants), 0)
    if wanted:
        return saving_for(wanted)
    return progress.ship_fund if "buy_ships" in obs.running_kinds() else 0


async def keep_ship_fund(hq: HqClient, obs: Observation, progress: Progress, actions: list[Action]) -> None:
    """Define the fund for this tick, or remove it: before the decisions are applied, so an order finds its money."""
    progress.ship_fund = fund_target(obs, progress, actions)
    await keep_fund(hq, progress.ship_fund)
