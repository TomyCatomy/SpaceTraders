"""EXTRACTION and after: start the one extraction operation (kind `extraction`) with what can run now."""
from scripts.startup.actions import Action, wait
from scripts.startup.config import StartupConfig
from scripts.startup.crew import Crew, extraction_crew, start_command
from scripts.startup.fleet import MINERS, SIPHONS
from scripts.startup.observe import Observation
from scripts.startup.phases.mining import add_mining, free_crew, plan_inputs
from scripts.startup.policy import EXTRACTION_STARTED, MINING_STARTED
from scripts.startup.progress import Phase, Progress
from scripts.startup.sites import LABELS, usable_choice


def extraction_phase(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """Extraction never holds the run up: the phase only hands over to the background work below."""
    return [Action("extraction:phase", "the extraction starts in the background", advance=Phase.GATE)]


def extraction(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    From EXTRACTION on, in the background: start the operation with whatever can run now (each site named from the
    sites its ships can reach and leave, `sites.py`; a site whose starts were refused twice makes way for the next
    best), the mining site only once surveys are cached; a mining site left out then is added to the running
    operation as soon as it can be (mining.py).
    """
    if not phase.at_least(Phase.EXTRACTION) or phase is Phase.DONE or MINING_STARTED in progress.milestones:
        return []
    if not (obs.classes().get(MINERS) or obs.classes().get(SIPHONS)):
        return []  # no drones: nothing to run
    since = progress.since("extraction", obs.now)
    if since is not None and since >= cfg.fetch_retry:
        _count_refusal(progress)
    if running := obs.of_kind("extraction"):
        started = [] if EXTRACTION_STARTED in progress.milestones else [
            Action("extraction", "the extraction runs", milestone=EXTRACTION_STARTED)]
        return started + add_mining(obs, progress, cfg, running[0])
    if EXTRACTION_STARTED in progress.milestones:
        return []  # it was stopped from outside: not started again
    crew = extraction_crew(obs, cfg, mine=obs.surveys >= cfg.min_surveys, refused=progress.refused_sites,
                           inputs=plan_inputs(obs, progress, cfg))
    blocked = [f"no survey possible: {ship}: {why}" for ship, why in sorted(obs.survey_blocked.items())]
    reasons = _out_of_reach(obs, progress.refused_sites, cfg) + blocked
    if crew is None:
        why = "; ".join(reasons) or f"no site to run yet ({obs.surveys} of {cfg.min_surveys} surveys cached)"
        return [wait("extraction", f"waiting: {why}")]
    notes = [wait("extraction:reach", f"leaving out: {'; '.join(reasons)}")] if reasons else []
    return notes + _start(obs, progress, cfg, crew)


def _start(obs: Observation, progress: Progress, cfg: StartupConfig, crew: Crew) -> list[Action]:
    mining = any(site["mode"] == "MINE" for site in crew.params["sites"])
    progress.pool_target_cut = sorted({*progress.pool_target_cut, *crew.from_pool})  # taken on purpose: not missing
    busy = [s for s in crew.ships if s in obs.leased]
    if busy:
        return free_crew(obs, busy, crew)
    since = progress.since("extraction", obs.now)
    if since is not None and since < cfg.fetch_retry:
        return [wait("extraction", f"the extraction start was refused {since:.0f} s ago; trying again")]
    progress.extraction_sites = [site["waypoint"] for site in crew.params["sites"]]
    return [_assign(crew, mining, cfg)]


def _assign(crew: Crew, mining: bool, cfg: StartupConfig) -> Action:
    text = f"start the extraction{'' if mining else ', the mining site to follow'}: {crew.params}"
    return Action("extraction", text, start_command(crew, ["startup", "startup:EXTRACTION"], cfg.route_trade),
                  milestone=EXTRACTION_STARTED)



def _count_refusal(progress: Progress) -> None:
    """A refused start or member command (the last one sent) counts once against the site its error names, else
    against the first site it named (the mining site leads the crew); the next one names the next best of that mode
    once twice refused. A command that went through counts nothing."""
    last = next((d for d in reversed(progress.decisions) if d.key == "extraction" and d.ok is not None), None)
    named = [s for s in progress.extraction_sites if last is not None and s in (last.error or "")]
    for site in (named or progress.extraction_sites[:1]) if last is not None and last.ok is False else []:
        progress.refused_sites[site] = progress.refused_sites.get(site, 0) + 1
    progress.extraction_sites = []


def _out_of_reach(obs: Observation, refused: dict[str, int], cfg: StartupConfig) -> list[str]:
    """Why a mode has no site to go to, for the decisions."""
    out = []
    for mode, label in LABELS.items():
        view = (obs.sites or {}).get(mode)
        if view is None or not view.known:
            continue
        if not view.reachable:
            out.append(f"no reachable {label} site: {', '.join(view.known)} out of reach of its ships")
        elif not any(view.within(w) for w in view.reachable):
            out.append(f"no {label} site {_range_text(cfg)}: {', '.join(view.reachable)}")
        elif view.choices and not any(view.within(c.waypoint) for c in view.choices):
            far = ", ".join(c.waypoint for c in view.choices)
            out.append(f"no surveyed {label} site {_range_text(cfg)}: {far}")
        elif view.choices and usable_choice(view, refused) is None:
            out.append(f"no {label} site left to try: {', '.join(c.waypoint for c in view.choices)} refused")
    return out


def _range_text(cfg: StartupConfig) -> str:
    return (f"within a {cfg.site_flight_max} s flight of a fuel station and a relocation of "
            f"{cfg.site_relocation_max} s")
