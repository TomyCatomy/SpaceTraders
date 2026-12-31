"""Whether new systems are claimed. Freely until the first freighter; then only while the last `claim_window` of trading
made `claim_drop` less than the run's best such window (`claim_check.py`). Never in the last `claim_min_hours` before
the reset or while all investment is halted. A pause holds the exploration's `max_systems` at what is claimed; else it
is `UNCAPPED`. Its probes keep reading what is claimed."""
from scripts.common.earning.reset import hours_left
from scripts.expand.config import ExpandConfig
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
    if progress.growth.mode == "halt":
        return f"no ship investment: {progress.growth.reason}"
    check = progress.claim_check
    if progress.growth.freighter_at is None or check.claim:
        return None
    if check.at is None:
        return "the trade profit is not measured yet"
    return (f"the last {cfg.claim_window / 3600:g} h made {check.profit:,}, not {cfg.claim_drop:.0%} below "
            f"the best {check.peak:,}")


def claim_limit(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    """The running exploration's `max_systems` now."""
    if paused(look, progress, cfg) is None:
        return UNCAPPED
    return min(look.running.params.get("max_systems", UNCAPPED), max(1, len(look.view.systems)))
