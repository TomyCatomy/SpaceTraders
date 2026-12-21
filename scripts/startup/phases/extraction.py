"""EXTRACTION: start the one extraction operation (`StartOperation`, kind `extraction`), or go on without it."""
from runtime.control import RemoveMembers, StopOperation
from scripts.startup.actions import Action, wait
from scripts.startup.config import StartupConfig
from scripts.startup.crew import Crew, extraction_crew, start_command
from scripts.startup.observe import Observation
from scripts.startup.phases.common import EXTRACTION_SKIPPED
from scripts.startup.plan import wanted_goods
from scripts.startup.policy import EXTRACTION_STARTED
from scripts.startup.progress import Phase, Progress
from scripts.startup.sites import LABELS, usable_choice


def extraction(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    Once surveys are cached, start the operation with the crew by role, each site named from the sites its ships can
    reach and leave (`sites.py`: the best one, cruising before drifting; a site whose starts were refused twice makes
    way for the next best); a mode with no reachable site is left out at once, with the reason as a decision (no
    waiting for it); with a reachable but unsurveyed mining site the start waits for surveys, and after half of
    `extraction_wait` the mining site is left out; after all of it, go on without extraction.
    """
    if EXTRACTION_STARTED in progress.milestones or obs.of_kind("extraction"):
        return [Action("extraction", "the extraction runs", advance=Phase.GATE, milestone=EXTRACTION_STARTED)]
    since = progress.since("extraction", obs.now)
    if since is not None and since >= cfg.fetch_retry:
        _count_refusal(progress)
    waited = (obs.now - progress.milestones.get(Phase.EXTRACTION, obs.now)).total_seconds()
    if _waiting_for_surveys(obs, progress, waited < cfg.extraction_wait / 2):
        return [wait("extraction", f"waiting for a survey of a reachable site: {obs.surveys} of {cfg.min_surveys}")]
    crew = extraction_crew(obs, cfg, mine=waited < cfg.extraction_wait / 2, refused=progress.refused_sites,
                           inputs=wanted_goods(progress.plan, obs.chain) if progress.plan else ())
    reasons = _out_of_reach(obs, progress.refused_sites)
    if crew is None or waited > cfg.extraction_wait:
        late = f"not started within {cfg.extraction_wait:.0f} s"
        why = "; ".join(reasons) or ("no site to run" if crew is None else late)
        return [Action("extraction", f"going on without extraction: {why}", advance=Phase.GATE,
                       milestone=EXTRACTION_SKIPPED)]
    notes = [wait("extraction:reach", f"leaving out: {'; '.join(reasons)}")] if reasons else []
    return notes + _start(obs, progress, cfg, crew)


def _start(obs: Observation, progress: Progress, cfg: StartupConfig, crew: Crew) -> list[Action]:
    mining = any(site["mode"] == "MINE" for site in crew.params["sites"])
    if mining and obs.surveys < cfg.min_surveys:
        return [wait("extraction", f"waiting for surveys: {obs.surveys} of {cfg.min_surveys} cached")]
    progress.pool_target_cut = sorted({*progress.pool_target_cut, *crew.from_pool})  # taken on purpose: not missing
    busy = [s for s in crew.ships if s in obs.leased]
    if busy:
        return _free(obs, busy, crew)
    since = progress.since("extraction", obs.now)
    if since is not None and since < cfg.fetch_retry:
        return [wait("extraction", f"the extraction start was refused {since:.0f} s ago; trying again")]
    progress.extraction_sites = [site["waypoint"] for site in crew.params["sites"]]
    return [_assign(crew, mining)]


def _assign(crew: Crew, mining: bool) -> Action:
    text = f"start the extraction{'' if mining else ' without the mining site'}: {crew.params}"
    return Action("extraction", text, start_command(crew, ["startup", "startup:EXTRACTION"]),
                  milestone=EXTRACTION_STARTED)


def _count_refusal(progress: Progress) -> None:
    """The last start was refused: it counts once against the site its error names, else against the first site it
    named (the mining site leads the crew); the next start names the next best of that mode once twice refused."""
    last = next((d for d in reversed(progress.decisions) if d.key == "extraction" and d.ok is False), None)
    named = [s for s in progress.extraction_sites if last is not None and s in (last.error or "")]
    for site in named or progress.extraction_sites[:1]:
        progress.refused_sites[site] = progress.refused_sites.get(site, 0) + 1
    progress.extraction_sites = []


def _waiting_for_surveys(obs: Observation, progress: Progress, patient: bool) -> bool:
    """A mining site some ship reaches exists, but none is surveyed yet."""
    view = (obs.sites or {}).get("MINE")
    untried = [w for w in (view.reachable if view else []) if w not in obs.refused_surveys]  # refused: not waited for
    return bool(patient and view is not None and untried and not view.choices)


def _out_of_reach(obs: Observation, refused: dict[str, int]) -> list[str]:
    """Why a mode has no site to go to, for the decisions."""
    out = []
    for mode, label in LABELS.items():
        view = (obs.sites or {}).get(mode)
        if view is None or not view.known:
            continue
        if not view.reachable:
            out.append(f"no reachable {label} site: {', '.join(view.known)} out of reach of its ships")
        elif view.choices and usable_choice(view, refused) is None:
            out.append(f"no {label} site left to try: {', '.join(c.waypoint for c in view.choices)} refused")
    return out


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
