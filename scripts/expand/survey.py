"""What the claimed systems hold, for the report: markets, shipyards, rocks and the trade routes to them."""
import logging

from scripts.common.api import HqUnavailable
from scripts.expand.config import ExpandConfig
from scripts.expand.hq import ExpandHq
from scripts.expand.look import Look
from scripts.expand.progress import ExpandProgress, Found

ROUTES = 10
log = logging.getLogger("expand")


def note_systems(look: Look, progress: ExpandProgress) -> list[str]:
    """Keep the claimed systems up to date; returns the news for the log."""
    if look.view is None:
        return []
    progress.operation_id = look.view.actor_id
    progress.probes = sorted(p.ship for p in look.view.probes if p.step != "LOST")
    news = []
    for claim in look.view.systems:
        found = progress.systems.setdefault(claim.system, Found(depth=claim.depth))
        if claim.first_read_complete and claim.reached and not found.read:
            news.append(f"{claim.system} ({claim.depth} jumps) is read")
            progress.surveyed_at = None  # read it for the report now
        found.reached, found.read = claim.reached, found.read or bool(claim.reached and claim.first_read_complete)
    return news


async def survey(hq: ExpandHq, look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> None:
    last = progress.surveyed_at
    if not progress.systems or (last is not None and (look.now - last).total_seconds() < cfg.survey_every):
        return
    try:
        for system, found in progress.systems.items():
            if found.reached:
                await _read(hq, system, found)
    except HqUnavailable as error:
        log.warning("the systems were not read, tried again next tick: %s", error)
        return
    if progress.routed_at is None or (look.now - progress.routed_at).total_seconds() >= cfg.survey_every:
        progress.routed_at = look.now  # asked for again only then, answered or not
        await _routes(hq, progress)
    progress.surveyed_at = look.now


async def _routes(hq: ExpandHq, progress: ExpandProgress) -> None:
    """The costliest read of HQ: unanswered, the last routes are kept until the next survey, not asked every tick."""
    try:
        progress.routes = [f"{r.description} ({r.credits_per_hour:,.0f}/h per ship)"
                           for r in await hq.inter_routes(ROUTES)]
    except HqUnavailable as error:
        log.warning("the routes between systems were not read: %s", error)


async def _read(hq: ExpandHq, system: str, found: Found) -> None:
    waypoints = await hq.waypoints(system) or []
    found.markets = len(await hq.markets(system))
    found.shipyards = sorted({t.type for y in await hq.shipyards(system) for t in y.shipyard.shipTypes})
    found.asteroids = sum(1 for w in waypoints if "ASTEROID" in w.type)
    found.gas_giants = sum(1 for w in waypoints if w.type == "GAS_GIANT")
