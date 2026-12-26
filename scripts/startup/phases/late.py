"""GATE: buy the gate's buyers and run BuildGate to completion."""
from scripts.startup.actions import Action, start, wait
from scripts.startup.buying import owned, purchase
from scripts.startup.config import SHUTTLE, StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.gate_caps import caps
from scripts.startup.observe import Observation
from scripts.startup.phases.common import GATE_COMPLETE, extracting
from scripts.startup.phases.trickle import tune
from scripts.startup.progress import Phase, Progress


def gate(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Action]:
    """
    With a trade pool: (from `gate_start_credits`) one BuildGate with no ship of its own that borrows up to
    `gate_buyers` pool ships (the pool keeps trading while they are not needed). It is the one operation still started
    with `StartActor`: `StartOperation` needs a ship to lead a gate and this one has none. Without a pool: shuttles
    bought up to transports + `gate_buyers`, and the free haulers as its buyers, borrowing none. Started
    again (after `gate_retry`) if it ends with the gate unfinished. Complete (as cached): DONE.
    """
    if obs.gate is None or obs.gate_complete:
        what = "no jump gate in the home system" if obs.gate is None else f"the gate {obs.gate} is complete"
        return [Action("gate", what, advance=Phase.DONE, milestone=GATE_COMPLETE if obs.gate else None)]
    if obs.of_kind("build_gate"):
        return tune(obs, progress, cfg, Phase.GATE) or [wait("gate", "BuildGate runs")]
    pool = obs.trade_pool()
    target = cfg.transports + cfg.gate_buyers
    if pool is None and SHUTTLE in {t for types in obs.yards.values() for t in types} and owned(obs, SHUTTLE) < target:
        return [purchase(obs, progress, cfg, SHUTTLE, target)]
    buyers = [] if pool is not None else _free_haulers(obs)[:max(1, cfg.gate_buyers)]
    if (not buyers and pool is None) or obs.credits is None or obs.credits < cfg.gate_start_credits:
        return [wait("gate", f"gate: buyers {buyers}, credits {obs.credits} (start at {cfg.gate_start_credits})")]
    since = progress.since("gate", obs.now)
    if since is not None and since < cfg.gate_retry:
        return [wait("gate", f"BuildGate ended {since:.0f} s ago with the gate unfinished; retry later")]
    borrow = cfg.gate_buyers if pool is not None else 0
    state = {"kind": "build_gate", "system": obs.system, "gate": obs.gate, "buyers": buyers, "borrow": borrow,
             "route_trade": cfg.route_trade, "max_unit_price": caps(obs, progress, cfg)}
    return [start("gate", f"build the gate {obs.gate} with {buyers or 'ships borrowed from the pool'} (borrowing "
                          f"{borrow}), credits {obs.credits}, max unit price "
                          f"{state['max_unit_price']}", state)]


def _free_haulers(obs: Observation) -> list[str]:
    """Haulers no actor holds, the extraction's left out (its transports may be between legs)."""
    held = extracting(obs)
    return [s for s in obs.free(HAULERS) if s not in held]
