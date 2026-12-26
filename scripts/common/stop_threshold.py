"""HQ's `min_stop_profit` (credits a stop must add before a trip trades there) moves to keep the request use near
`cfg.usage_target`: up when above it (fewer trade stops), down when below, never under 1. Damped: one move per
`cfg.threshold_interval`, none within `cfg.usage_band`, at most half as much again or half less. It moves from the
value HQ holds, measured over the last interval's requests."""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from scripts.common.actions import Action
from scripts.common.api import HqUnavailable, SetTradingSettings
from scripts.common.progress import Record

KEY = "stop_threshold"
CEILING = 1_000_000  # so it can come down again in a reasonable time


@dataclass(frozen=True)
class UsageSettings:
    usage_target: float = 0.7  # the share of the request limit `min_stop_profit` is moved to aim at
    usage_band: float = 0.05  # ... within this it stays
    threshold_interval: float = 600.0  # seconds between its moves (and the usage window measured)


def next_threshold(current: int, share: float, cfg: UsageSettings) -> int:
    off = share - cfg.usage_target
    if abs(off) <= cfg.usage_band:
        return current
    moved = round(current * (1 + max(-0.5, min(0.5, 2 * off))))
    moved = max(current + 1, moved) if off > 0 else min(current - 1, moved)
    return max(1, min(CEILING, moved))


async def threshold_actions(hq, progress: Record, now: datetime, cfg: UsageSettings,
                            action: Callable[..., Action] = Action, start: int | None = None) -> list[Action]:
    """The move due now, as an `action` of the calling script. `start`: what a record that never tuned sets first
    (None: it keeps HQ's value and waits one interval before the first move)."""
    since = progress.since(KEY, now)
    if since is None and start is not None:
        text = f"trading along trips: a stop must add {start} credit"
        return [action(KEY, text, SetTradingSettings(min_stop_profit=start))]
    if since is not None and since < cfg.threshold_interval:
        return []
    progress.attempts[KEY] = now
    if since is None:
        return []
    try:
        current = await hq.min_stop_profit()
        share = await hq.request_share(minutes=round(cfg.threshold_interval / 60))
    except HqUnavailable:
        return []
    moved = next_threshold(current, share, cfg)
    if moved == current:
        return []
    text = f"request use {share:.0%}: a stop must now add {moved} credits (was {current})"
    return [action(KEY, text, SetTradingSettings(min_stop_profit=moved))]
