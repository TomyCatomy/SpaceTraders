"""Checks 2 and 3: the gate gets nothing although there are credits, or a material is cheap enough (pure)."""
from datetime import datetime

from scripts.startup.checks.facts import GateFact, MaterialFact
from scripts.startup.checks.finding import CheckThresholds, Finding, held, minutes
from scripts.startup.config import StartupConfig


def pile_limit(cfg: StartupConfig, th: CheckThresholds) -> int:
    return max(cfg.gate_surplus, cfg.gate_reserve + th.pile_margin)


def judge_pile(now: datetime, gate: GateFact | None, state: dict, cfg: StartupConfig,
               th: CheckThresholds) -> list[Finding]:
    """`state`: since when credits are high with these fulfilled counts."""
    limit = pile_limit(cfg, th)
    if gate is None or gate.credits < limit:
        state.clear()
        return []
    if state.get("fulfilled") != gate.fulfilled:
        state.clear()
        state["fulfilled"] = dict(gate.fulfilled)
    idle = held(state, "since", now)
    if idle < th.gate_stall_seconds:
        return []
    return [Finding("gate:stalled", f"{gate.credits} credits (at least {limit}) but the gate's supplied counts "
                                    f"{gate.fulfilled} have not moved for {minutes(idle)}: {gate.why}")]


def judge_materials(now: datetime, materials: dict[str, MaterialFact], state: dict,
                    th: CheckThresholds) -> list[Finding]:
    """`state`: per material since when it has been cheap enough with nothing bought."""
    for good in [g for g in state if g not in materials]:
        del state[good]
    findings = []
    for good, fact in materials.items():
        if fact.bought_at is not None:  # idle from the latest purchase on
            state[good] = fact.bought_at.isoformat()
        idle = held(state, good, now)
        if idle < th.material_idle_seconds:
            continue
        cap = "no cap" if fact.ceiling is None else f"ceiling {fact.ceiling}"
        cause = fact.why or ("no batch for it: no idle buyer (none borrowed), credits not above the gate's reserve, "
                             "or the rest is already aboard")
        findings.append(Finding(f"gate:material:{good}", f"{good} costs {fact.price} ({cap}), {fact.remaining} still "
                                                         f"needed, none bought for {minutes(idle)}: {cause}"))
    return findings
