"""PLAN: read the gate's materials and the supply chain, find each material's maker, store the GatePlan."""
from actors.fetch import FetchConstructionState, FetchSupplyChainState
from scripts.startup.actions import Action, advance, wait
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.common import fetch
from scripts.startup.plan import build_plan
from scripts.startup.progress import Phase, Progress


def plan(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    No gate (or a complete one): nothing to plan. Else the static reads first (construction site, supply chain; no ship
    needed), then wait for a market exporting every material to be known, up to `plan_wait` since PLAN began, and store
    the plan (materials without a known maker are marked so). A stored plan is kept: PLAN is left at once.
    """
    if progress.plan is not None or obs.gate is None or obs.gate_complete:
        return [advance(Phase.TRADE, "no gate to plan" if progress.plan is None else "gate plan already stored")]
    reads = []
    if obs.gate_needs is None:
        reads.append(fetch(obs, progress, cfg, "fetch:gate", "read the gate's construction site",
                           FetchConstructionState(system=obs.system, waypoint=obs.gate)))
    if obs.chain is None:
        reads.append(fetch(obs, progress, cfg, "fetch:supply_chain", "read the supply chain", FetchSupplyChainState()))
    if reads:
        return reads
    missing = [g for g in obs.gate_needs if not obs.makers.get(g)]
    began = progress.milestones.get(Phase.PLAN, obs.now)
    if missing and (obs.now - began).total_seconds() < cfg.plan_wait:
        return [wait("plan", f"plan waits for a known maker of {missing}")]
    gate_plan = build_plan(obs.now, obs.gate, obs.gate_needs, obs.chain, obs.makers, obs.resting)
    note = f"gate plan: {gate_plan.text()}" + (f"; no maker known for {missing}" if missing else "")
    return [Action("plan", note, plan=gate_plan), advance(Phase.TRADE, "gate planned")]
