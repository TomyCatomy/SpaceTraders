"""The tick's investment steps (growth/), once the gate is complete. One HQ cannot answer is left out this tick."""
import logging
from collections.abc import Callable
from pathlib import Path

from scripts.common.actions import Action
from scripts.common.api import HqUnavailable
from scripts.expand.config import ExpandConfig
from scripts.expand.growth import (
    buy_freighters,
    drop_explore,
    keep_yard_prices,
    shed_shuttles,
    station_probes,
    top_up,
    watch,
)
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress

log = logging.getLogger("expand")


async def grow(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig, haul: Path,
               save: Callable[[], None]) -> list[Action]:
    """Measure the freighters, settle the mode, top up exploring and set its cap."""
    if not look.gate_complete:
        return []
    try:
        actions = await watch(hq, look, progress, cfg, haul)
    except HqUnavailable as error:
        log.warning("the freighters were not measured this tick: %s", error)
        return []
    try:
        return actions + await top_up(hq, look, progress, cfg, save)
    except HqUnavailable as error:
        log.warning("exploring was not topped up this tick: %s", error)
        return actions


async def shed(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    """Shuttles sold; the ones being sold stay out of this tick's trading even if HQ did not answer."""
    if not look.gate_complete:
        return []
    try:
        return await shed_shuttles(hq, look, progress, cfg)
    except HqUnavailable as error:
        log.warning("no shuttle was sold this tick: %s", error)
        look.leased.update(progress.growth.selling)
        return []


async def invest(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig,
                 haul: Path) -> list[Action]:
    """Rule 3's drop, the freighters' purchases, their yards' prices and the probes kept there."""
    if not look.gate_complete:
        return []
    try:
        actions = await drop_explore(hq, look, progress, cfg)
        actions += await buy_freighters(hq, look, progress, cfg, haul)
        actions += await keep_yard_prices(hq, look, progress, cfg)
        return actions + await station_probes(hq, look, progress, cfg)
    except HqUnavailable as error:
        log.warning("no investment step this tick: %s", error)
        return []
