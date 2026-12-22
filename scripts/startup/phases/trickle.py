"""The gate's trickle, FLEET to EXTRACTION: BuildGate alongside growth, and the stages of its price cap, every phase."""
from actors.build_gate import BuildGateState
from actors.fetch import FetchConstructionState
from runtime.control import UpdateOperation
from scripts.startup import gate_caps as g
from scripts.startup.actions import Action, start, wait
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.common import fetch
from scripts.startup.progress import Phase, Progress

TRICKLE = (Phase.FLEET, Phase.EXTRACTION)


def trickle(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    With a trade pool and a measured net per hour: start BuildGate (no ship of its own, borrowing
    `gate_trickle_borrow` pool ships) that buys only at stage 0's cap (`gate_trickle_premium` x the resting price) and
    only the allowance of one window above the credits (`gate_caps.reserve`: `gate_trickle_share` of the net per
    hour), so the market recovers between lots and growth purchases, ranked above the gate by the budget, keep
    their cash. Started again after `gate_retry` if it ends unfinished.
    """
    if not cfg.gate_trickle or phase not in TRICKLE or obs.gate is None or obs.gate_complete:
        return []
    if obs.of_kind("build_gate") or obs.trade_pool() is None:
        return []
    if obs.gate_goods is None:
        return [fetch(obs, progress, cfg, "fetch:gate", "read the gate's construction site",
                      FetchConstructionState(system=obs.system, waypoint=obs.gate))]
    net, since = g.net_per_hour(obs, progress), progress.since("gate", obs.now)
    pause = g.paused(obs, progress, cfg)
    caps = g.caps(cfg, obs.resting, obs.gate_goods, 0, pause)
    if not net or net <= 0 or not any(caps.values()) or (since is not None and since < cfg.gate_retry):
        return [wait("gate", f"trickle waits: net {net}, resting {obs.resting}, started {since} s ago")]
    state = BuildGateState(system=obs.system, gate=obs.gate, borrow=cfg.gate_trickle_borrow, max_unit_price=caps,
                           credit_reserve=g.reserve(cfg, obs, net))
    action = start("gate", f"trickle the gate {obs.gate}: stage 0, caps {caps} ({cfg.gate_trickle_premium} x resting "
                           f"{obs.resting}), {cfg.gate_trickle_share:.0%} of {net:,.0f}/h net, reserve "
                           f"{state.credit_reserve}", state)
    return [Action(action.key, action.text, action.command, milestone=f"{g.STAGE}0")]


def tune(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    The running BuildGate's live params (`PATCH /operations/{id}`): every `gate_trickle_window` the reserve (the next
    allowance); at once, and as a Decision, when the credits reach the next stage (the cap multiple rises, the
    milestone `gate_stage:n` records it; stages never go down). The GATE phase: the highest stage, `gate_reserve`
    and `gate_buyers` borrowed ships, i.e. the burst. Nothing when the params already are the wanted ones.
    """
    gate = next(iter(obs.of_kind("build_gate")), None)
    if gate is None or obs.gate_goods is None or not (cfg.gate_trickle or cfg.gate_stages):
        return []
    applied = g.applied_stage(progress)
    stage = g.stage_for(cfg, obs.credits, applied, phase)
    full, pause = phase.at_least(Phase.GATE), g.paused(obs, progress, cfg)
    rich = g.surplus_multiples(obs, cfg)  # idle credits: all buyers, at the surplus caps, down to `gate_surplus`
    floor = cfg.gate_surplus if rich else cfg.gate_reserve
    wanted = {"credit_reserve": floor if full or rich else g.reserve(cfg, obs, g.net_per_hour(obs, progress)),
              "borrow": cfg.gate_surplus_buyers if rich
              else cfg.gate_buyers if full else cfg.gate_trickle_borrow,
              "max_unit_price": g.full_cap(cfg, obs.resting, obs.gate_goods, pause, rich) if full
              else g.caps(cfg, obs.resting, obs.gate_goods, stage, pause, rich)}
    changed = stage != applied
    since = progress.since("gate:tune", obs.now)
    if not changed and since is not None and since < cfg.gate_trickle_window:
        return []
    values = {k: v for k, v in wanted.items() if getattr(gate, k) != v}
    if not values and not changed:
        return []
    text = (f"gate stage {stage} of {len(g.stages(cfg))}: cap {rich or g.multiple(cfg, stage)} x resting "
            f"{obs.resting} at credits {obs.credits}; {values}; paused {sorted(pause.values())}")
    command = UpdateOperation(operation_id=gate.actor_id, params=values) if values else None
    return [Action("gate:tune", text, command, milestone=f"{g.STAGE}{stage}" if changed else None, quiet=not changed)]
