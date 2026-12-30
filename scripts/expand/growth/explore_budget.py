"""Rules 1 and 3's money: the `explore` budget, an allowance an hour that only probes and their jumps draw from,
topped up every hour; rule 3 drops more on it. The exploration gets what the budget has left as its `max_spend`
(the most it may have spent in all; `actors/explore/purchases.py`)."""
from scripts.common.api import BudgetState
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.verdict import HALT
from scripts.expand.hq import ExpandHq
from scripts.expand.look import PROBE, Look
from scripts.expand.progress import ExpandProgress

NAME = "explore"
# Probes and their jumps draw it first. Filled after fuel (10) and trading (3), with the piggy bank's funding (2) but
# ahead of it by name.
PRIORITY, FUNDING = 3, 2
ROUTES = [{"kind": "SHIP", "key_prefix": f"ship:{PROBE}:"}, {"kind": "JUMP", "key_prefix": "jump:probe:"}]
ROOM_KEY = f"ship:{PROBE}:expand"


def body(cfg: ExpandConfig) -> dict:
    return {"target": cfg.explore_budget, "refill_seconds": cfg.explore_refill, "priority": PRIORITY,
            "funding": FUNDING, "routes": ROUTES}


async def explore_budget(hq: ExpandHq) -> BudgetState | None:
    return next((b for b in await hq.budgets() if b.name == NAME), None)


async def keep_explore_budget(hq: ExpandHq, cfg: ExpandConfig) -> BudgetState | None:
    """Define it (sent every tick: what is left of it stays) and read what it has."""
    await hq.set_budget(NAME, body(cfg))
    return await explore_budget(hq)


def left(budget: BudgetState | None) -> int:
    return 0 if budget is None else (budget.balance or 0) + budget.drop


async def probe_cap(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    """What the exploration may have spent in all: what it has, plus what is left. Halted: what it has."""
    spent = look.view.spent if look.view else 0
    budget = await keep_explore_budget(hq, cfg)
    return spent if progress.growth.mode == HALT else spent + left(budget)
