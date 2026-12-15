"""
The phases' decisions: for each phase, what to do now, as pure functions of the Observation and the Progress
(`decide`). Each returns Actions (actions.py): a command for the dispatcher, a phase change, a milestone, or a reason
to wait. Submodules: `common` (one-off reads, the credits refresh every phase makes), `early` (BOOT, PROBES, FLEET),
`trade` (TRADE), `command` (the command ship's contracts-or-trading choice, every phase from TRADE), `extraction`
(EXTRACTION), `late` (GATE, EARN), `refill` (the trade pool back to `trade_ships`, every phase from FLEET on),
`labels` (the run's operations carry the `startup` label).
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
from scripts.startup.phases.trade import trade
from scripts.startup.progress import Phase, Progress

PHASES = {Phase.BOOT: boot, Phase.PROBES: probes, Phase.TRADE: trade, Phase.FLEET: fleet, Phase.EXTRACTION: extraction,
          Phase.GATE: gate, Phase.EARN: earn, Phase.DONE: lambda obs, progress, cfg: []}


def decide(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    command = command_ship(obs, progress, cfg) if phase.at_least(Phase.TRADE) and phase is not Phase.DONE else []
    return refresh_agent(obs, progress, cfg) + command + PHASES[phase](obs, progress, cfg) + (
        refill(obs, progress, cfg, phase) if phase.at_least(Phase.FLEET) else []) + (
        label_operations(obs, phase) if phase.at_least(Phase.TRADE) else [])


__all__ = [
    "EXTRACTION_SKIPPED", "GATE_COMPLETE", "PHASES", "TARGET_REACHED", "decide",
]
