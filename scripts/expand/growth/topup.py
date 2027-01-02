"""Exploring's top-up out of leftover cash, while no freighter is to be bought: no shipyard is known to sell one, or
the investment is in the explore mode. Once a period, what was earned since the last top-up (at most one period back,
`earned.py`), held to the cash no budget's target needs, is dropped on the `explore` budget, on top of rules 1 and 3.
Each earning is counted once: the window's end is saved before the drop is sent. Once freighters can be bought again
(a seller is known and the mode is not explore), what is unspent is taken back."""
import logging
from collections.abc import Callable
from datetime import timedelta

from scripts.common.actions import Action
from scripts.common.api import BudgetState, HqUnavailable
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.earned import surplus
from scripts.expand.growth.explore_budget import NAME, explore_budget, keep_explore_budget, probe_cap
from scripts.expand.growth.verdict import EXPLORE, HALT
from scripts.expand.growth.yards import seller_known
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

log = logging.getLogger("expand")
SINK = "expansion"  # the budget that takes all the cash left: what it holds is leftover, not needed


async def top_up(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig,
                 save: Callable[[], None]) -> list[Action]:
    """Sets `probe_cap` again when the budget changed, so the money may be spent this tick."""
    g = progress.growth
    due = g.topup_at is None or (look.now - g.topup_at).total_seconds() >= cfg.explore_refill
    if g.mode == HALT or not (g.extra or (cfg.explore_topup and due)):
        return []
    budget = await explore_budget(hq)
    if budget is None:
        return []
    g.extra = min(g.extra, budget.drop)  # spent out of the drop, after rule 3's money
    if not await _wanted(hq, look, progress, cfg):
        actions = await _withdraw(hq, progress, cfg, budget) if g.extra else []
    else:
        actions = await _grant(hq, look, progress, cfg, budget, save) if due else []
    if actions:
        g.probe_cap = await probe_cap(hq, look, progress, cfg)
    return actions


async def _wanted(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> bool:
    """On, and the money is not for a freighter now."""
    if not cfg.explore_topup:
        return False
    return progress.growth.mode == EXPLORE or not await seller_known(hq, look, progress, cfg)


async def _grant(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, budget: BudgetState,
                 save: Callable[[], None]) -> list[Action]:
    g = progress.growth
    since = look.now - timedelta(seconds=cfg.explore_refill)
    since = max(since, g.topup_at) if g.topup_at else since
    earned = await surplus(hq, since, look.now, g.extra_given - g.extra)
    leftover = look.credits - sum(b.cash_target for b in await hq.budgets() if b.name != SINK)
    amount = max(0, min(earned, leftover))
    if g.topup_at is None:  # before the first top-up moves HQ's `dropped_at`
        g.floor_dropped_at = g.floor_dropped_at or budget.dropped_at
    g.topup_at, g.extra_given = look.now, g.extra
    save()  # first: a crash loses this window's top-up, never grants it twice
    if not amount:
        return []
    await hq.drop_cash(NAME, amount, f"extra:{look.now.isoformat()}")
    g.extra = g.extra_given = g.extra + amount
    return [Action("explore:topup", f"exploring gets {amount:,} more of leftover cash (earned {earned:,}, "
                                    f"{leftover:,} free)", milestone="explore:topup")]


async def _withdraw(hq: ExpandHq, progress: ExpandProgress, cfg: ExpandConfig, budget: BudgetState) -> list[Action]:
    """HQ cannot lower a drop: the budget is defined anew (its allowance full again) and rule 3's unspent re-dropped."""
    g = progress.growth
    amount, floor = g.extra, budget.drop - g.extra
    try:
        await hq.remove_budget(NAME)
        g.extra, g.extra_given = 0, g.extra_given - amount  # what was spent stays no cost of the next window
        await keep_explore_budget(hq, cfg)
        if floor > 0:
            await hq.drop_cash(NAME, floor, f"floor:{g.topup_at.isoformat()}")
    except HqUnavailable as error:
        log.warning("the unspent top-up was not taken back: %s", error)
        return []
    return [Action("explore:topup", f"freighters are to be bought again: {amount:,} of exploring's unspent top-up is "
                                    "taken back", milestone="explore:topup-ended")]
