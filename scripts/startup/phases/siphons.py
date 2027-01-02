"""Siphon drones added to the config after the extraction started: bought, joined to it, given idle transports."""
from scripts.common.api import AddMembers, RunningActor
from scripts.common.earning.transports import short_unmeasured
from scripts.startup.actions import Action, wait
from scripts.startup.buying import owned, purchase
from scripts.startup.config import SIPHON, StartupConfig
from scripts.startup.fleet import HAULERS, SIPHONS
from scripts.startup.observe import Observation
from scripts.startup.phases.traders import trades_waiting
from scripts.startup.progress import Phase, Progress
from scripts.startup.sites import SIPHON as SIPHONING

KEY = "siphons"


def siphons(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    From EXTRACTION on, for the running extraction's gas giant site (FLEET bought the drones of a new run; this
    catches up a run that is past it): join free siphon drones to it, up to `siphons`; buy the ones still missing
    (an ordinary BuyShips order: the budget decides, asked again after `buy_retry`); and, while the transports'
    worth is not yet measured (transports.py takes over then) and the site's sizing asks for more than there are,
    lend it an idle cargo ship (none while trades wait). No transport is ever bought.
    """
    if not phase.at_least(Phase.EXTRACTION) or phase is Phase.DONE:
        return []
    op, site = _gas_site(obs)
    if site is None:
        return []
    room = cfg.siphons - len(site.extractors)
    if room > 0 and (free := obs.free(SIPHONS)[:room]):
        return _add(obs, progress, cfg, op, "extractor", free, site.waypoint)
    sold = any(SIPHON in types for types in obs.yards.values())
    if sold and owned(obs, SIPHON) < cfg.siphons:
        return [purchase(obs, progress, cfg, SIPHON, cfg.siphons)]
    short = len(site.extractors) > 1 and short_unmeasured(obs.haul, op)
    if short and not trades_waiting(obs) and (idle := obs.free(HAULERS)[:1]):
        return _add(obs, progress, cfg, op, "transport", idle, None)
    return []


def _gas_site(obs: Observation):
    for op in obs.of_kind("extraction"):
        if not op.stopping and (site := next((s for s in op.sites if s.mode == SIPHONING), None)):
            return op, site
    return None, None


def _add(obs: Observation, progress: Progress, cfg: StartupConfig, op: RunningActor, role: str, ships: list[str],
         waypoint: str | None) -> list[Action]:
    since = progress.since(KEY, obs.now)
    if since is not None and since < cfg.fetch_retry:
        return [wait(KEY, f"the last siphon site command was {since:.0f} s ago")]
    order = AddMembers(operation_id=op.actor_id, role=role, ships=ships, site=waypoint)
    return [Action(KEY, f"add {role} {ships} to the extraction for the gas giant site", order)]
