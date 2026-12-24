"""
The phases' decisions: for each phase, what to do now, as pure functions of the Observation and the Progress
(`decide`). Each returns Actions (actions.py): a command for the dispatcher, a phase change, a milestone, or a reason
to wait. Submodules: `common` (one-off reads, the credits refresh every phase makes), `early` (BOOT, PROBES, FLEET),
`trade` (TRADE), `command` (the command ship's contracts-or-trading choice, every phase from TRADE), `extraction`
(EXTRACTION), `late` (GATE, EARN), `siphons` (siphon drones
added to a running extraction), `feed_stop` (a delivered material's
feeds end), `refill` (the trade pool back to `trade_ships`, every phase from FLEET on),
`topup` (the probes the system still needs, every phase from TRADE on), `scouts` (one scout operation per
system), `labels` (the run's operations carry the
`startup` label).
"""
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.command import command_ship
from scripts.startup.phases.common import GATE_COMPLETE, TARGET_REACHED, refresh_agent
from scripts.startup.phases.early import boot, fleet, probes
from scripts.startup.phases.extraction import extraction, extraction_phase
from scripts.startup.phases.feed import feed
from scripts.startup.phases.feed_crew import once_per_ship
from scripts.startup.phases.feed_stop import wind_down
from scripts.startup.phases.labels import label_operations
from scripts.startup.phases.late import earn, gate
from scripts.startup.phases.next import next_hooks
from scripts.startup.phases.plan import plan, replan
from scripts.startup.phases.pool_size import resize
from scripts.startup.phases.refill import refill
from scripts.startup.phases.scouts import consolidate_scouts
from scripts.startup.phases.siphons import siphons
from scripts.startup.phases.topup import topup
from scripts.startup.phases.trade import trade
from scripts.startup.phases.transports import transports
from scripts.startup.phases.trickle import TRICKLE, trickle, tune
from scripts.startup.policy import SURVEYS_DONE
from scripts.startup.progress import Phase, Progress
from scripts.startup.sites import usable_choice

PHASES = {Phase.BOOT: boot, Phase.PROBES: probes, Phase.PLAN: plan, Phase.TRADE: trade, Phase.FLEET: fleet,
          Phase.EXTRACTION: extraction_phase, Phase.GATE: gate, Phase.EARN: earn,
          Phase.DONE: lambda obs, progress, cfg: []}


def _gate_early(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """The gate's trickle and its price stages while growth goes on (FLEET, EXTRACTION; GATE tunes its own)."""
    if phase not in TRICKLE:
        return []
    return tune(obs, progress, cfg, phase) + trickle(obs, progress, cfg, phase)


def _surveys_done(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """Record once that the surveys gave the miners a site worth working (the survey rule stops by this milestone,
    not by the live count): enough surveys, and a usable mining site among them. A surveyed site too far off to pay
    does not count, so the surveyor goes on."""
    if not phase.at_least(Phase.EXTRACTION) or obs.surveys < cfg.min_surveys or SURVEYS_DONE in progress.milestones:
        return []
    if obs.sites is not None and usable_choice(obs.sites.get("MINE"), progress.refused_sites) is None:
        return []
    text = f"{obs.surveys} valid surveys cached: the survey tour can end"
    return [Action("surveys", text, milestone=SURVEYS_DONE, quiet=True)]


def decide(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """The phase's actions and the refill, with the probe top-up (only when the others start no purchase this tick)."""
    command = command_ship(obs, progress, cfg, phase) if phase.at_least(Phase.TRADE) and phase is not Phase.DONE else []
    sizing = resize(obs, progress, cfg, phase)  # first: the rest decides by the size
    refilling = sizing + (refill(obs, progress, cfg, phase) if phase.at_least(Phase.FLEET) else [])
    later = PHASES[phase](obs, progress, cfg) + refilling + _gate_early(obs, progress, cfg, phase) + (
        extraction(obs, progress, cfg, phase) + siphons(obs, progress, cfg, phase)
        + transports(obs, progress, cfg, phase) + feed(obs, progress, cfg, phase)
        + wind_down(obs, progress, cfg, phase))
    later = once_per_ship(later)
    probes = [] if not phase.at_least(Phase.TRADE) or any(a.command is not None for a in later) else (
        topup(obs, progress, cfg, phase))
    scouts = consolidate_scouts(obs) if phase.at_least(Phase.PROBES) else []
    surveys = _surveys_done(obs, progress, cfg, phase) + replan(obs, progress, cfg, phase) + (
        next_hooks(obs, progress, cfg, phase))
    return refresh_agent(obs, progress, cfg) + surveys + command + probes + scouts + later + (
        label_operations(obs, phase) if phase.at_least(Phase.TRADE) else [])


__all__ = [
    "GATE_COMPLETE", "PHASES", "TARGET_REACHED", "decide",
]
