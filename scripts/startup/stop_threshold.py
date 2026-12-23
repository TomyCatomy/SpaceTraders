"""HQ's `min_stop_profit` (credits a stop must add before a trip trades there) starts at 1, then moves to keep the
request use near `cfg.usage_target`: up when above it (fewer trade stops), down when below, never under 1. Damped:
one move per `cfg.threshold_interval`, none within `cfg.usage_band`, at most half as much again or half less."""
from datetime import datetime

from scripts.startup.actions import Action
from scripts.startup.api import HqUnavailable, SetTradingSettings
from scripts.startup.config import StartupConfig
from scripts.startup.progress import Progress

KEY = "stop_threshold"
CEILING = 1_000_000  # so it can come down again in a reasonable time


def next_threshold(current: int, share: float, cfg: StartupConfig) -> int:
    off = share - cfg.usage_target
    if abs(off) <= cfg.usage_band:
        return current
    moved = round(current * (1 + max(-0.5, min(0.5, 2 * off))))
    moved = max(current + 1, moved) if off > 0 else min(current - 1, moved)
    return max(1, min(CEILING, moved))


async def threshold_actions(hq, progress: Progress, now: datetime, cfg: StartupConfig) -> list[Action]:
    if not cfg.route_trade:
        return []
    since = progress.since(KEY, now)
    if since is None:
        return [Action(KEY, "trading along trips: a stop must add 1 credit", SetTradingSettings(min_stop_profit=1))]
    if since < cfg.threshold_interval:
        return []
    progress.attempts[KEY] = now
    try:
        current = await hq.min_stop_profit()
        share = await hq.request_share(minutes=round(cfg.threshold_interval / 60))
    except HqUnavailable:
        return []
    moved = next_threshold(current, share, cfg)
    if moved == current:
        return []
    text = f"request use {share:.0%}: a stop must now add {moved} credits (was {current})"
    return [Action(KEY, text, SetTradingSettings(min_stop_profit=moved))]
