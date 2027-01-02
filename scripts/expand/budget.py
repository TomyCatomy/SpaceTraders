"""The savings and expansion budgets of the exploring run, both filled after the fuel and trading budgets and
exploring's allowance (growth/explore_budget.py; the fuel budget, per ship owned, is kept here: common/fuel_budget.py).

The piggy bank ("ships", the startup run's ship fund taken over) holds the price of the next freighter
(`freighters.py`, `ExpandProgress.freighter_fund`) and of the small trader or the haulers' jumps `markets/acquire.py`
wants (`ship_fund`); only those purchases and the jumps of ships with a hold draw from it, and it is removed while
nothing is wanted.
The expansion budget is filled after it and takes everything left: there is no cap on exploring. Its probes and jumps
draw from it, and what trading and contracts need beyond their own budget comes out of it too. No jump needs a budget of
its own: it may draw from any of them (runtime/budget/specs.py)."""
import logging

from scripts.common.api import HqUnavailable
from scripts.common.earning import ship_fund
from scripts.common.fuel_budget import fuel_target, keep_fuel_budget
from scripts.expand.config import ExpandConfig
from scripts.expand.growth import EXPLORE_BUDGET
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

log = logging.getLogger("expand")
NAME = "expansion"
PRIORITY, FUNDING = 1, 0  # filled after the fuel budget (10), trading (3), the piggy bank (2) and budgets set by hand
FUND_PRIORITY = 2  # a trader's claim draws the piggy bank first
EARNING = [{"kind": k, "main_first": True, "jumps": True} for k in ("CONTRACT", "TRADE", "FEED")]
ROUTES = [{"kind": "SHIP"}, {"kind": "JUMP"}, *EARNING]


def fund_body(target: int, cfg: ExpandConfig, freighter: int = 0) -> dict:
    """`target`: the small trader's or the jumps' savings; `freighter`: the freighter's, which jumps only draw from
    while jumps are saved for too (the haulers' own would drain it)."""
    routes = [{"kind": "SHIP", "key_prefix": f"ship:{cfg.freighter_type}:"}] if freighter else []
    if target or not freighter:
        routes += [{"kind": "SHIP", "key_prefix": f"ship:{cfg.trader_type}:"},
                   {"kind": "JUMP", "key_prefix": "jump:hauler:"}]
    return {"target": target + freighter, "priority": FUND_PRIORITY, "funding": ship_fund.FUNDING, "routes": routes}


def expansion_body(target: int) -> dict:
    return {"target": target, "priority": PRIORITY, "funding": FUNDING, "routes": ROUTES}


async def _set(hq: ExpandHq, name: str, body: dict) -> None:
    """Define the budget, or remove it (target 0): an HQ that does not answer is asked again next tick."""
    try:
        if body["target"]:
            await hq.set_budget(name, body)
        else:
            await hq.remove_budget(name)
    except HqUnavailable as error:
        log.warning("%s budget: %s", name, error)


async def _fuel(hq: ExpandHq, look: Look, cfg: ExpandConfig) -> None:
    """The fuel budget, the startup run's taken over; it stays when this run ends."""
    try:
        await keep_fuel_budget(hq, fuel_target(cfg, look.ships, look.owned, cfg.haul_settings()))
    except HqUnavailable as error:
        log.warning("fuel budget: %s", error)


async def keep_budgets(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    """Before the tick's purchases are ordered, so they find their money. Never before the gate: the ship fund is
    the startup run's until then."""
    if look.gate_complete:
        await _fuel(hq, look, cfg)
        await _set(hq, ship_fund.NAME, fund_body(progress.ship_fund, cfg, progress.freighter_fund))
        await _set(hq, NAME, expansion_body(look.credits))


async def remove_budgets(hq: ExpandHq, cfg: ExpandConfig) -> None:
    await _set(hq, ship_fund.NAME, fund_body(0, cfg))
    await _set(hq, NAME, expansion_body(0))
    await _set(hq, EXPLORE_BUDGET, {"target": 0})
