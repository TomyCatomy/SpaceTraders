"""EXTRACTION: start the one extraction operation (`StartOperation`, kind `extraction`), or go on without it."""
from runtime.control import RemoveMembers, StopOperation
from scripts.startup.actions import Action, wait
from scripts.startup.config import StartupConfig
from scripts.startup.crew import Crew, extraction_crew, start_command
from scripts.startup.observe import Observation
from scripts.startup.phases.common import EXTRACTION_SKIPPED
from scripts.startup.policy import EXTRACTION_STARTED
from scripts.startup.progress import Phase, Progress


def extraction(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    Once surveys are cached, start the operation with the crew by role (the job ranks the sites, "auto"); after half
    of `extraction_wait` without a start, the mining site is left out (no reachable surveyed asteroid: the siphon
    site alone); after all of it, go on without extraction. Both are logged decisions.
    """
    if EXTRACTION_STARTED in progress.milestones or obs.of_kind("extraction"):
        return [Action("extraction", "the extraction runs", advance=Phase.GATE, milestone=EXTRACTION_STARTED)]
    waited = (obs.now - progress.milestones.get(Phase.EXTRACTION, obs.now)).total_seconds()
    crew = extraction_crew(obs, cfg, mine=waited < cfg.extraction_wait / 2)
    if crew is None or waited > cfg.extraction_wait:
        why = "no site to run" if crew is None else f"not started within {cfg.extraction_wait:.0f} s"
        return [Action("extraction", f"going on without extraction: {why}", advance=Phase.GATE,
                       milestone=EXTRACTION_SKIPPED)]
    mining = any(site["mode"] == "MINE" for site in crew.params["sites"])
    if mining and obs.surveys < cfg.min_surveys:
        return [wait("extraction", f"waiting for surveys: {obs.surveys} of {cfg.min_surveys} cached")]
    busy = [s for s in crew.ships if s in obs.leased]
    if busy:
        return _free(obs, busy, crew)
    since = progress.since("extraction", obs.now)
    if since is not None and since < cfg.fetch_retry:
        return [wait("extraction", f"the extraction start was refused {since:.0f} s ago; trying again")]
    return [_assign(crew, mining)]


def _assign(crew: Crew, mining: bool) -> Action:
    text = f"start the extraction{'' if mining else ' without the mining site'}: {crew.params}"
    return Action("extraction", text, start_command(crew, ["startup", "startup:EXTRACTION"]),
                  milestone=EXTRACTION_STARTED)


def _free(obs: Observation, busy: list[str], crew: Crew) -> list[Action]:
    """The surveyor's survey tour ends once enough surveys are cached; crew ships the trade pool still holds are
    taken out of it (held; the job lifts the hold); other busy crew is waited for."""
    pool, in_pool = obs.trade_pool(), [s for s in busy if s in crew.from_pool]
    if pool is not None and any(s in pool.ships for s in in_pool):
        ships = [s for s in in_pool if s in pool.ships]
        return [Action("extraction:pool", f"take {ships} out of the trade pool {pool.actor_id} for the extraction",
                       RemoveMembers(operation_id=pool.actor_id, ships=ships))]  # held until the start lifts it
    tours = [s for s in obs.of_kind("sequence") if getattr(s, "ship", None) in busy]
    if tours:
        return [Action(f"cancel:{s.actor_id}", f"enough surveys: end the survey tour of {s.ship}",
                       StopOperation(operation_id=s.actor_id)) for s in tours]
    return [wait("extraction", f"waiting for the crew to be free: {busy}")]
