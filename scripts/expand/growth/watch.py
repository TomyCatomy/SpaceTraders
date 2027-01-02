"""Each tick: measure the freighters, note the first one, settle the mode, and set what exploring may spend."""
import logging
from pathlib import Path

from scripts.common.actions import Action
from scripts.common.api import HqUnavailable
from scripts.common.earning.reset import hours_left
from scripts.common.haul import load_record
from scripts.expand.config import ExpandConfig
from scripts.expand.growth.buy import owned
from scripts.expand.growth.explore_budget import probe_cap
from scripts.expand.growth.metrics import add_sample, per_ship_hour
from scripts.expand.growth.spread import buying_yard, headings, spreads
from scripts.expand.growth.verdict import Metrics, verdict
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

log = logging.getLogger("expand")
SOURCE = "sequence"  # the requests of the freighters' legs: their top-level actor kind
MIN_DATA = 3600.0  # seconds measured before the rate judges a payback


async def watch(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, haul: Path) -> list[Action]:
    g = progress.growth
    ships = owned(look, cfg)
    if g.freighter_at is None and (ships or await _freighter_bought(hq, cfg)):
        g.freighter_at = look.now
    _busy(g, look, ships, cfg)
    g.covered += add_sample(g.samples, look.now, len(ships), cfg.profit_window)
    hauls = load_record(haul, look.now).hauls
    g.rate = per_ship_hour(g.samples, hauls, cfg.profit_window, look.now)
    full = g.covered >= cfg.profit_window
    if full and g.rate is not None:
        g.peak = max(g.rate, g.peak or g.rate)
    idle = sum((look.now - g.busy[s.symbol]).total_seconds() >= cfg.freighter_idle_seconds for s in ships)
    metrics = Metrics(len(ships), idle, await _wait(hq, cfg), g.rate, g.peak, full,
                      await _repays(hq, look, progress, cfg, haul))
    mode, reason = verdict(metrics, cfg)
    actions = [] if mode == g.mode else [Action("growth", f"investing: {mode}{f' ({reason})' if reason else ''}",
                                                milestone=f"invest:{mode}")]
    g.mode, g.reason = mode, reason
    g.probe_cap = await probe_cap(hq, look, progress, cfg)
    return actions


async def _freighter_bought(hq: ExpandHq, cfg: ExpandConfig) -> bool:
    """One on its way counts too."""
    groups = await hq.ledger_groups("kind", "good")
    return any(x.keys["kind"] == "SHIP_PURCHASE" and x.keys["good"] == cfg.freighter_type and x.units for x in groups)


def _busy(g, look: Look, ships: list, cfg: ExpandConfig) -> None:
    """A new ship counts as busy when first seen, and after a gap in watching all of them do."""
    stale = not g.samples or (look.now - g.samples[-1][0]).total_seconds() >= cfg.freighter_idle_seconds
    names = {s.symbol for s in ships}
    g.busy = {s: at for s, at in g.busy.items() if s in names}
    for name in names:
        if stale or name not in g.busy or name in look.leased:
            g.busy[name] = look.now


async def _wait(hq: ExpandHq, cfg: ExpandConfig) -> float | None:
    try:
        return (await hq.source_waits(cfg.wait_minutes)).get(SOURCE)
    except HqUnavailable as error:  # an HQ that records no requests: the other rules still hold
        log.warning("the request waits are not known: %s", error)
        return None


async def _repays(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig,
                  haul: Path) -> bool | None:
    """At `payback_share` of the measured rate, before the reset, less the delivery (if it gets one)."""
    g = progress.growth
    if g.rate is None or g.covered < MIN_DATA:
        return None
    prices = await hq.ship_type_prices(cfg.freighter_type)
    if not prices:
        return None
    jumps = min((c.jumps if c.yard_jumps is None else c.yard_jumps for c in g.candidates), default=1)
    heading = await headings(hq, look, owned(look, cfg), haul)
    if not await spreads(hq, look, progress, cfg, buying_yard(prices, look, cfg), heading):
        jumps = 0
    cost = prices[0].purchase_price + (look.jump_price or cfg.antimatter_estimate) * jumps
    hours = hours_left(progress.reset_at, look.now) - jumps * cfg.jump_hours
    return g.rate > 0 and cfg.payback_share * g.rate * max(0.0, hours) >= cost
