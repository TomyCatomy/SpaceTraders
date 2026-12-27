"""Which mode the investment is in (pure)."""
from dataclasses import dataclass

from scripts.expand.config import ExpandConfig

BUY, EXPLORE, HALT = "buy", "explore", "halt"


@dataclass
class Metrics:
    freighters: int
    idle: int
    wait: float | None  # the freighters' requests' average queue wait, seconds
    rate: float | None  # profit per freighter ship-hour, latest window
    peak: float | None
    full: bool  # a whole window was measured
    repays: bool | None  # whether another freighter would pay back (None: not measured yet)


def verdict(m: Metrics, cfg: ExpandConfig) -> tuple[str, str]:
    """(mode, why not "buy"). Stopping everything goes over exploring."""
    why = []
    if m.freighters and m.idle >= cfg.idle_share * m.freighters - 1e-9:
        why.append(f"{m.idle} of {m.freighters} freighters are idle")
    if m.wait is not None and m.wait > cfg.wait_limit:
        why.append(f"the freighters' requests wait {m.wait:.0f} s")
    if m.repays is False:
        why.append("another freighter would not pay back before the reset")
    if why:
        return HALT, "; ".join(why)
    if m.full and m.peak and m.peak > 0 and m.rate is not None and m.rate <= (1 - cfg.drop_share) * m.peak:
        return EXPLORE, f"{m.rate:,.0f}/h a freighter, at its best {m.peak:,.0f}/h"
    return BUY, ""
