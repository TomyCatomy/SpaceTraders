"""
The phases' decisions: for each phase, what to do now, as pure functions of the Observation and the Progress
(`decide`). Each returns Actions (actions.py): a command for the dispatcher, a phase change, a milestone, or a reason
to wait. Submodules: `common` (one-off reads, the credits refresh every phase makes), `early` (BOOT, PROBES, FLEET),
`trade` (TRADE), `command` (the command ship's contracts-or-trading choice, every phase from TRADE), `extraction`
(EXTRACTION), `late` (GATE, EARN), `refill` (the trade pool back to `trade_ships`, every phase from FLEET on).
"""
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress
from support.old_startup.phases.command import command_ship
from support.old_startup.phases.common import EXTRACTION_SKIPPED, GATE_COMPLETE, TARGET_REACHED, refresh_agent
from support.old_startup.phases.early import boot, fleet, probes
from support.old_startup.phases.extraction import extraction
from support.old_startup.phases.late import earn, gate
from support.old_startup.phases.refill import refill
from support.old_startup.phases.trade import trade

PHASES = {Phase.BOOT: boot, Phase.PROBES: probes, Phase.TRADE: trade, Phase.FLEET: fleet, Phase.EXTRACTION: extraction,
          Phase.GATE: gate, Phase.EARN: earn, Phase.DONE: lambda obs, progress, cfg: []}


def decide(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    command = command_ship(obs, progress, cfg) if phase.at_least(Phase.TRADE) and phase is not Phase.DONE else []
    return refresh_agent(obs, progress, cfg) + command + PHASES[phase](obs, progress, cfg) + (
        refill(obs, progress, cfg, phase) if phase.at_least(Phase.FLEET) else [])


__all__ = [
    "EXTRACTION_SKIPPED", "GATE_COMPLETE", "PHASES", "TARGET_REACHED", "decide",
]
