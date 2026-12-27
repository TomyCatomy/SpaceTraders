"""Whether new systems are claimed. Paused while at least as many read systems wait for a ship (the backlog) as there
are idle small traders plus `claim_spare`, and in the last `claim_min_hours` before the reset. A pause holds the
exploration's `max_systems` at what is claimed; else it is `UNCAPPED`. Its probes keep reading what is claimed."""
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
    if progress.growth.mode == "explore":  # the freighters need new systems: the ships' backlog does not hold claims
        return None
    if progress.backlog is not None and progress.backlog >= progress.idle_traders + cfg.claim_spare:
        return f"{progress.backlog} read systems wait for a ship, {progress.idle_traders} traders are idle"
    return None


def claim_limit(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> int:
    """The running exploration's `max_systems` now."""
    if paused(look, progress, cfg) is None:
        return UNCAPPED
    return min(look.running.params.get("max_systems", UNCAPPED), max(1, len(look.view.systems)))
