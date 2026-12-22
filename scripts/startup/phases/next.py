"""NEXT hooks (off by default): once the gate is complete, record where it leads. A decision and a record only."""
from actors.fetch import FetchJumpGateState
from scripts.startup.actions import Action
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.common import fetch
from scripts.startup.progress import Phase, Progress

NEXT_HOOKS = "next_hooks"


def next_hooks(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    With `next_hooks`, in EARN with a complete gate: read its connections (a fetch actor), then once (milestone
    `next_hooks`) store them in `Progress.next_stage` (system -> the shipyards known there) and say so as a decision.
    Nothing is jumped or bought: the next stage (probes through the gate, buying beyond it, cross-system trade)
    is built on this record.
    """
    if not cfg.next_hooks or phase is not Phase.EARN or not obs.gate_complete or NEXT_HOOKS in progress.milestones:
        return []
    if obs.connections is None:
        return [fetch(obs, progress, cfg, "fetch:jump_gate", "read the gate's connections",
                      FetchJumpGateState(system=obs.system, waypoint=obs.gate))]
    progress.next_stage = dict(obs.beyond)
    known = {s: y for s, y in obs.beyond.items() if y}
    return [Action("next", f"the gate {obs.gate} leads to {obs.connections}; shipyards known beyond: {known or 'none'}",
                   milestone=NEXT_HOOKS)]
