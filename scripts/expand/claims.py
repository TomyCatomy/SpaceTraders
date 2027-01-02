"""Whether new systems are claimed. Freely until the first freighter; then only while the investment rules say to
explore instead of buying freighters (`growth/verdict.py`: one verdict for both). Never in the last `claim_min_hours`
before the reset or while all investment is halted. A pause holds the exploration's `max_systems` at what is claimed;
else it is `UNCAPPED`. Its probes keep reading what is claimed."""
from scripts.common.earning.reset import hours_left
from scripts.expand.config import ExpandConfig
from scripts.expand.growth import EXPLORE, HALT
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

UNCAPPED = 1_000_000  # max_systems: explore needs a number (its own default is 30)


def paused(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> str | None:
    """Why no system is to be claimed now (None: claim)."""
    if not cfg.pause_claims:
        return None
    hours = hours_left(progress.reset_at, look.now)
    if hours <= cfg.claim_min_hours:
        return f"{hours:.0f} h to the reset"
    g = progress.growth
    if g.mode == HALT:
        return f"no ship investment: {g.reason}"
    if g.freighter_at is None or g.mode == EXPLORE:
        return None
    if g.covered < cfg.profit_window or g.rate is None or g.peak is None:
        return "the profit per freighter hour is not measured over a whole window yet"
    return f"a freighter makes {g.rate:,.0f}/h, not {cfg.drop_share:.0%} below its best {g.peak:,.0f}/h"


def claim_limit(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    """The running exploration's `max_systems` now."""
    if paused(look, progress, cfg) is None:
        return UNCAPPED
    return min(look.running.params.get("max_systems", UNCAPPED), max(1, len(look.view.systems)))
