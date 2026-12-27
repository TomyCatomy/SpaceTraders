"""What exploring may spend on probes: an hourly allowance, handed to the exploration as its `max_spend` (the most
it may have spent in all)."""
from datetime import timedelta

from scripts.expand.config import ExpandConfig
from scripts.expand.growth.verdict import BUY, HALT
from scripts.expand.hq import ExpandHq
from scripts.expand.look import PROBE, Look
from scripts.expand.progress import ExpandProgress


def hourly(credits: int, cfg: ExpandConfig) -> int:
    return max(cfg.explore_floor, int(cfg.explore_share * credits))


async def probe_cap(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    spent = look.view.spent if look.view else 0
    mode = progress.growth.mode
    if mode == HALT or (mode == BUY and not cfg.explore_while_buying):
        return spent
    return spent + max(0, hourly(look.credits, cfg) - await spent_lately(hq, look))


async def spent_lately(hq: ExpandHq, look: Look) -> int:
    """Probes bought and exploring probes' jumps in the last hour."""
    groups = await hq.ledger_groups("actor_kind", "kind", "good", since=look.now - timedelta(hours=1))
    return -sum(g.net for g in groups
                if (g.keys["kind"] == "SHIP_PURCHASE" and g.keys["good"] == PROBE)
                or (g.keys["kind"] == "JUMP" and g.keys["actor_kind"] == "explore"))
