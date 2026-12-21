"""TOPUP, every phase after PROBES: buy the probes the system still needs (parked at yards, scouting markets)."""
from scripts.startup.actions import Action
from scripts.startup.buying import fleet_missing, owned, probes_wanted, purchase
from scripts.startup.config import PROBE, StartupConfig
from scripts.startup.fleet import HAULERS
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress
from scripts.startup.scouting import scouting_note


def topup(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    A run that has fewer probes than `probes_wanted` (credits were short in PROBES, markets were found later, or the
    run is older than this rule) buys one more at a time, as the other purchases leave room: TRADE waits until the
    trade pool is full, FLEET until the extraction fleet is bought; in GATE (incomplete) the order keeps
    `gate_reserve` untouched, else `contract_reserve`. The new probe is idle, so the `scout` rule (or a `stay` rule
    for an unparked yard) puts it to work: it joins the balanced scouts, whose shares are re-cut.
    """
    if phase in (Phase.BOOT, Phase.PROBES, Phase.PLAN, Phase.DONE):
        return []
    wanted, have = probes_wanted(obs, cfg), owned(obs, PROBE)
    if have >= wanted or not any(PROBE in types for types in obs.yards.values()):
        return []
    if phase is Phase.TRADE and cfg.trade_ships > 0 and len(obs.classes().get(HAULERS, [])) < cfg.trade_ships:
        return []
    if phase is Phase.FLEET and fleet_missing(obs, cfg):
        return []
    gate_open = phase is Phase.GATE and obs.gate is not None and not obs.gate_complete
    reserve = max(cfg.contract_reserve, cfg.gate_reserve) if gate_open else cfg.contract_reserve
    action = purchase(obs, progress, cfg, PROBE, have + 1, reserve)
    if action.waiting:
        return [action]
    return [Action(action.key, f"probes {have} of {wanted} wanted ({scouting_note(obs, cfg)}): {action.text}",
                   action.command)]
