"""
The phases' decisions: for each phase, what to do now, as pure functions of the Observation and the Progress
(`decide`). Each returns Actions (actions.py): a command for the dispatcher, a phase change, a milestone, or a reason
to wait. Submodules: `common` (one-off reads, the credits refresh every phase makes), `early` (BOOT, PROBES, FLEET),
`extraction` (EXTRACTION), `late` (GATE, EARN).
"""
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.common import EXTRACTION_SKIPPED, GATE_COMPLETE, TARGET_REACHED, refresh_agent
from scripts.startup.phases.early import boot, fleet, probes
from scripts.startup.phases.extraction import extraction
from scripts.startup.phases.late import earn, gate
from scripts.startup.progress import Phase, Progress

PHASES = {Phase.BOOT: boot, Phase.PROBES: probes, Phase.FLEET: fleet, Phase.EXTRACTION: extraction,
          Phase.GATE: gate, Phase.EARN: earn, Phase.DONE: lambda obs, progress, cfg: []}


def decide(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    return refresh_agent(obs, progress, cfg) + PHASES[phase](obs, progress, cfg)


__all__ = [
    "EXTRACTION_SKIPPED", "GATE_COMPLETE", "PHASES", "TARGET_REACHED", "decide",
]
