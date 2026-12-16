"""
The phases' decisions: for each phase, what to do now, as pure functions of the Observation and the Progress
(`decide`). Each returns Actions (actions.py): a command for the dispatcher, a phase change, a milestone, or a reason
to wait. Submodules: `common` (one-off reads, the credits refresh every phase makes), `early` (BOOT, PROBES, FLEET),
`trade` (TRADE), `command` (the command ship's contracts-or-trading choice, every phase from TRADE), `extraction`
(EXTRACTION), `late` (GATE, EARN), `refill` (the trade pool back to `trade_ships`, every phase from FLEET on),
`topup` (the probes the system still needs, every phase from TRADE on), `scouts` (one scout operation per
system), `labels` (the run's operations carry the
`startup` label).
"""
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.command import command_ship
from scripts.startup.phases.common import EXTRACTION_SKIPPED, GATE_COMPLETE, TARGET_REACHED, refresh_agent
from scripts.startup.phases.early import boot, fleet, probes
from scripts.startup.phases.extraction import extraction
from scripts.startup.phases.labels import label_operations
from scripts.startup.phases.late import earn, gate
from scripts.startup.phases.refill import refill
from scripts.startup.phases.scouts import consolidate_scouts
from scripts.startup.phases.topup import topup
from scripts.startup.phases.trade import trade
from scripts.startup.phases.trickle import TRICKLE, trickle, tune
from scripts.startup.progress import Phase, Progress

PHASES = {Phase.BOOT: boot, Phase.PROBES: probes, Phase.TRADE: trade, Phase.FLEET: fleet, Phase.EXTRACTION: extraction,
          Phase.GATE: gate, Phase.EARN: earn, Phase.DONE: lambda obs, progress, cfg: []}


def _gate_early(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """The gate's trickle and its price stages while growth goes on (FLEET, EXTRACTION; GATE tunes its own)."""
    if phase not in TRICKLE:
        return []
    return tune(obs, progress, cfg, phase) + trickle(obs, progress, cfg, phase)


def decide(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """The phase's actions and the refill, with the probe top-up (only when the others start no purchase this tick)."""
    command = command_ship(obs, progress, cfg) if phase.at_least(Phase.TRADE) and phase is not Phase.DONE else []
    refilling = refill(obs, progress, cfg, phase) if phase.at_least(Phase.FLEET) else []
    later = PHASES[phase](obs, progress, cfg) + refilling + _gate_early(obs, progress, cfg, phase)
    probes = [] if not phase.at_least(Phase.TRADE) or any(a.command is not None for a in later) else (
        topup(obs, progress, cfg, phase))
    scouts = consolidate_scouts(obs) if phase.at_least(Phase.PROBES) else []
    return refresh_agent(obs, progress, cfg) + command + probes + scouts + later + (
        label_operations(obs, phase) if phase.at_least(Phase.TRADE) else [])


__all__ = [
    "EXTRACTION_SKIPPED", "GATE_COMPLETE", "PHASES", "TARGET_REACHED", "decide",
]
