"""The expansion budget: what exploring and the next trader may spend, ship purchases and jumps both draw from it.

HQ fills it after the fuel and trading budgets. Its target is what the next steps cost: the claims under way, one
probe and its jumps for each further system in reach that would pay back before the reset, a first probe a start
would buy, and the trader `markets/acquire.py` saves for (`ExpandProgress.ship_fund`). It is set (or removed) every
tick after the gate, and the ship fund it replaces (the startup run's `ships`) is taken over."""
import logging

from scripts.common.api import HqUnavailable
from scripts.common.earning import ship_fund
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.money import Money, measure
from scripts.expand.progress import ExpandPhase, ExpandProgress
from scripts.expand.start import seed

log = logging.getLogger("expand")
NAME = "expansion"
PRIORITY = FUNDING = 1  # filled after the fuel budget (10) and the trading budget (2)
ROUTES = [{"kind": "SHIP"}, {"kind": "JUMP"}]


def target(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    money = measure(look, cfg)
    stopped = any(o.id == progress.operation_id and o.status == "stopped" for o in look.operations)
    if look.running is None and stopped:
        return progress.ship_fund
    systems = _next_systems(look, progress, cfg, money)
    buys_seed = systems and look.running is None and seed(look, progress)[0] is None
    first = (look.probe_price or cfg.probe_estimate) if buys_seed else 0
    way = money.committed + systems * money.cost + first
    return ship_fund.saving_for(way) + progress.ship_fund


def _next_systems(look: Look, progress: ExpandProgress, cfg: ExpandConfig, money: Money) -> int:
    """The further systems to hold money for: those in reach (at least one until everything is explored)."""
    if not money.pays:
        return 0
    found = len(look.view.frontier) if look.view else 0
    wanted = found if progress.phase == ExpandPhase.DONE else max(1, found)
    return wanted if cfg.max_systems is None else max(0, min(wanted, cfg.max_systems - money.held))


async def set_expansion(hq: ExpandHq, credits: int) -> None:
    """Define the budget at `credits`, or remove it (0): an HQ that does not answer is asked again next tick."""
    try:
        if credits:
            body = {"target": credits, "priority": PRIORITY, "funding": FUNDING, "routes": ROUTES}
            await hq.set_budget(NAME, body)
        else:
            await hq.remove_budget(NAME)
    except HqUnavailable as error:
        log.warning("expansion budget: %s", error)


async def keep_expansion_budget(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    """Before the tick's purchases are ordered, so they find their money. Never before the gate: the ship fund is
    the startup run's until then."""
    if look.gate_complete:
        await set_expansion(hq, target(look, progress, cfg))
        await ship_fund.keep_fund(hq, 0)  # after the new one holds its money
