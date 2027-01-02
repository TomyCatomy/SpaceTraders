"""Rule 3: once rules 1 and 2 are done, exploring gets another allowance, as a one-time drop on its budget: at most
one an hour, and only up to one unspent (so what exploring cannot use never piles up and holds the freighter back)."""
from scripts.common.actions import Action
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.explore_budget import NAME, ROOM_KEY, explore_budget, left
from scripts.expand.growth.verdict import HALT
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress


async def drop_explore(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    g = progress.growth
    if g.mode == HALT or g.shuttle_wanted is not False:  # rule 2 comes first
        return []
    budget = await explore_budget(hq)
    # Once a top-up was made, HQ's `dropped_at` is its, not this rule's
    if budget is None or _recent(g.floor_dropped_at or (None if g.topup_at else budget.dropped_at), look, cfg):
        return []
    extra = min(g.extra, budget.drop)  # the top-up's money, not this rule's
    amount = cfg.explore_drop - (budget.drop - extra)
    if amount <= 0 or (await hq.budget_room(ROOM_KEY, "SHIP") or 0) < left(budget) - extra + amount:
        return []  # ... and rule 1: the money must be there
    await hq.drop_cash(NAME, amount, look.now.isoformat())
    g.floor_dropped_at = look.now
    return [Action("explore:drop", f"exploring gets another {amount:,}", milestone="explore:dropped")]


def _recent(dropped_at, look: Look, cfg: ExpandConfig) -> bool:
    return dropped_at is not None and (look.now - dropped_at).total_seconds() < cfg.drop_interval
