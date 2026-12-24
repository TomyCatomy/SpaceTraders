"""The tick's decisions (pure): wait for the gate, start the exploration, move its claim limit, end."""
from scripts.common.actions import Action, wait
from scripts.common.api import StartActor, UpdateOperation
from scripts.expand.config import ExpandConfig
from scripts.expand.look import Look
from scripts.expand.money import Money, claim_limit, measure
from scripts.expand.progress import ExpandPhase, ExpandProgress
from scripts.expand.start import numbers, short, start


def decide(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    if look.gate_complete is None:
        return [_read_waypoints(look, progress, cfg)]
    if not look.gate_complete:
        what = f"the gate {look.gate} is not complete" if look.gate else f"{look.system} has no jump gate"
        return _to(progress, ExpandPhase.WAIT_GATE, what) + [wait("gate", f"{what}: the startup script builds it")]
    if look.running is None:
        return _not_running(look, progress, cfg)
    return _running(look, progress, cfg)


def _to(progress: ExpandProgress, phase: ExpandPhase, why: str) -> list[Action]:
    return [] if progress.phase == phase else [Action(f"phase:{phase}", why, advance=phase)]


def _read_waypoints(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> Action:
    since = progress.since("waypoints", look.now)
    if since is not None and since < cfg.retry_seconds:
        return wait("waypoints", "waiting for the home waypoints")
    return Action("waypoints", f"read the waypoints of {look.system}",
                  StartActor(state={"kind": "fetch_waypoints", "system": look.system}))


def _not_running(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    ours = next((o for o in look.operations if o.id == progress.operation_id), None)
    if ours is not None and ours.status == "stopped":
        return [wait("start", f"exploration {ours.id} was stopped by hand: not started again (start one in HQ, or "
                              "delete the report to let this script)")]
    why = "no exploration runs" if ours is None else f"exploration {ours.id} ended {ours.status}"
    return _to(progress, ExpandPhase.START, why) + [start(look, progress, cfg)]


def _running(look: Look, progress: ExpandProgress, cfg: ExpandConfig) -> list[Action]:
    op = look.running
    if progress.phase != ExpandPhase.DONE:
        actions = _to(progress, ExpandPhase.EXPLORE, f"exploration {op.id} runs")
    else:
        actions = []
    if op.status in ("starting", "paused") or look.view is None:
        return actions + [wait("explore", f"exploration {op.id} is {op.status}")]
    money = measure(look, cfg)
    cap = claim_limit(money, cfg)
    if _moved(money, cap, op.params.get("max_systems"), cfg):
        command = UpdateOperation(operation_id=op.id, params={"max_systems": cap})
        return actions + [Action("cap", f"claim up to {cap} systems: {numbers(money, look)}", command)]
    if _idle(look) and progress.idle_since is not None:
        if (look.now - progress.idle_since).total_seconds() >= cfg.settle_seconds and progress.phase != "DONE":
            return actions + [Action("done", "every system reachable through built gates is claimed and read",
                                     advance=ExpandPhase.DONE, milestone="explored")]
    elif progress.phase == ExpandPhase.DONE and look.view.frontier:
        return [Action("reopen", f"new systems are in reach: {look.view.frontier}", advance=ExpandPhase.EXPLORE)]
    return actions + [wait("explore", short(money) if not money.affordable else look.view.waiting or "exploring")]


def _moved(money: Money, cap: int, limit: int | None, cfg: ExpandConfig) -> bool:
    """Whether the claim limit is off by enough to set again: any step while money is tight, else a fifth of what is
    affordable (the measured cost of a system moves a little with every jump). Always when over `max_systems`."""
    if limit is None or (cfg.max_systems is not None and limit > cfg.max_systems):
        return True
    return abs(cap - limit) > money.affordable // 5


def _idle(look: Look) -> bool:
    """Room for more claims, yet nothing to claim and nothing under way."""
    view = look.view
    if view is None or look.running.params.get("max_systems", 0) <= len(view.systems):
        return False
    return not view.frontier and all(s.reached for s in view.systems) and all(
        p.step in ("SETTLED", "LOST") for p in view.probes)


def idle_since(look: Look, progress: ExpandProgress):
    """When the exploration last began to have nothing left to do (None: it has)."""
    return (progress.idle_since or look.now) if _idle(look) else None
