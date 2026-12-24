"""The gate's trickle, FLEET to EXTRACTION: BuildGate alongside growth; and its price caps and buyers, every phase."""
from scripts.startup import gate_caps as g
from scripts.startup.actions import Action, start, wait
from scripts.startup.api import UpdateOperation
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.phases.common import fetch
from scripts.startup.progress import Phase, Progress

TRICKLE = (Phase.FLEET, Phase.EXTRACTION)


def trickle(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    With a trade pool and a measured net per hour: start BuildGate (no ship of its own, borrowing
    `gate_trickle_borrow` pool ships) that buys only up to the price caps (`gate_caps.caps`) and
    only the allowance of one window above the credits (`gate_caps.spend_cap`: `gate_trickle_share` of the net per
    hour), so the market recovers between lots and growth purchases, ranked above the gate by the budget, keep
    their cash. Started again after `gate_retry` if it ends unfinished.
    """
    if not cfg.gate_trickle or phase not in TRICKLE or obs.gate is None or obs.gate_complete:
        return []
    if obs.of_kind("build_gate") or obs.trade_pool() is None:
        return []
    if obs.gate_goods is None:
        return [fetch(obs, progress, cfg, "fetch:gate", "read the gate's construction site",
                      {"kind": "fetch_construction", "system": obs.system, "waypoint": obs.gate})]
    net, since = g.net_per_hour(obs, progress), progress.since("gate", obs.now)
    caps = g.caps(obs, progress, cfg)
    if not net or net <= 0 or caps is None or (since is not None and since < cfg.gate_retry):
        return [wait("gate", f"trickle waits: net {net}, caps {caps}, started {since} s ago")]
    state = {"kind": "build_gate", "system": obs.system, "gate": obs.gate, "borrow": cfg.gate_trickle_borrow,
             "route_trade": cfg.route_trade, "max_unit_price": caps, "max_spend": g.spend_cap(cfg, 0, net)}
    return [start("gate", f"trickle the gate {obs.gate}: caps {caps} ({_why(obs, cfg)}), "
                          f"{cfg.gate_trickle_share:.0%} of {net:,.0f}/h net, at most {state['max_spend']}", state)]


def _why(obs: Observation, cfg: StartupConfig) -> str:
    x = obs.gate_progress or 0.0
    return f"{g.multiple(cfg, x):.2f} x base at {x:.1%} of the gate delivered"


def _spend_limit(obs: Observation, progress: Progress, cfg: StartupConfig, gate, full: bool, rich) -> int | None:
    """With a surplus only what is above `gate_surplus`; else no limit in GATE and the window's allowance before."""
    if rich:
        return gate.spent + max(0, (obs.credits or 0) - cfg.gate_surplus)
    return None if full else g.spend_cap(cfg, gate.spent, g.net_per_hour(obs, progress))


def tune(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    The running BuildGate's live params (`PATCH /operations/{id}`): the price caps at once, as a Decision, whenever
    they differ (the gate's progress raises them); every `gate_trickle_window` `max_spend` (the next allowance) and
    `borrow`. The GATE phase: no spending limit and `gate_buyers` borrowed ships.
    """
    gate = next(iter(obs.of_kind("build_gate")), None)
    if gate is None or obs.gate_goods is None:
        return []
    full, rich = phase.at_least(Phase.GATE), g.surplus(obs, cfg)  # idle credits: more buyers, no allowance
    caps = g.caps(obs, progress, cfg)
    wanted = {"max_spend": _spend_limit(obs, progress, cfg, gate, full, rich),
              "borrow": cfg.gate_surplus_buyers if rich else cfg.gate_buyers if full else cfg.gate_trickle_borrow}
    new_caps = caps is not None and caps != gate.max_unit_price
    since = progress.since("gate:tune", obs.now)
    if not new_caps and since is not None and since < cfg.gate_trickle_window:
        return []
    values = {k: v for k, v in wanted.items() if getattr(gate, k) != v}
    if new_caps:
        values["max_unit_price"] = caps
    if not values:
        return []
    text = f"gate caps {_why(obs, cfg)}, credits {obs.credits}: {values}"
    command = UpdateOperation(operation_id=gate.actor_id, params=values)
    return [Action("gate:tune", text, command, quiet=not new_caps)]
