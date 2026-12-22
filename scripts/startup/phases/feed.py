"""FEED: keep the gate materials' makers supplied with their inputs, a window's worth at a time (never a burst)."""
from runtime.control import BuyDetail, BuyEntry, SlotEntry, StartOperation
from scripts.startup.actions import Action, wait
from scripts.startup.config import PROBE, StartupConfig
from scripts.startup.fleet import PROBES
from scripts.startup.observe import Observation
from scripts.startup.plan import BUY, Feed, feed_targets, feed_units
from scripts.startup.progress import Phase, Progress

FEEDING = (Phase.EXTRACTION, Phase.GATE)


def feed(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    With a plan and the gate unfinished, one `supply_market` operation per feed target (`plan.feed_targets`) that is
    not running and was not started in the last `feed_retry` seconds: `extract` ones only while an extraction runs,
    `buy` ones under the loss caps (`feed_loss_per_unit`, `feed_total_loss`) with `feed_borrow` pool ships as buyers.
    Its command ship is a free probe, else a new one is bought (it scouts when the operation ends).
    At most one is started per tick: two would take the same free probe, or both buy one (one buyer at a time).
    """
    if phase not in FEEDING or progress.plan is None or obs.gate_needs is None or obs.gate_complete:
        return []
    running = {(s.market, s.good) for s in obs.of_kind("supply_plan")}
    actions = []
    for target in feed_targets(progress.plan, obs.chain):
        since = progress.since(target.key, obs.now)
        if (target.market, target.good) in running or (since is not None and since < cfg.feed_retry):
            continue
        action = _start(obs, progress, cfg, target)
        if action.command is None or all(a.command is None for a in actions):
            actions.append(action)
    return actions


def _start(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed) -> Action:
    if target.source != BUY and not obs.of_kind("extraction"):
        return wait(target.key, f"feed {target.good} to {target.market}: no extraction runs yet")
    remaining = obs.gate_needs.get(target.material, 0)
    if remaining <= 0:
        return wait(target.key, f"feed {target.good} to {target.market}: {target.material} is complete")
    units = feed_units(target, remaining, progress.plan, obs.now, cfg.gate_hours, cfg.feed_window, cfg.feed_units_max)
    probe = next(iter(obs.free(PROBES)), None)
    if probe is None and (obs.credits or 0) < cfg.contract_reserve + cfg.price_estimates.get(PROBE, 0):
        return wait(target.key, f"feed {target.good} to {target.market}: no spare ship for it, credits {obs.credits}")
    if probe is None and obs.of_kind("buy_ships"):
        return wait(target.key, f"feed {target.good} to {target.market}: a ship is being bought")
    command = BuyEntry(buy=BuyDetail(type=PROBE, credit_reserve=cfg.contract_reserve)) if probe is None \
        else SlotEntry(ship=probe)
    params = {"market": target.market, "good": target.good, "units": units, "source": target.source}
    if target.source == BUY:
        params |= {"max_loss_per_unit": cfg.feed_loss_per_unit, "max_total_loss": cfg.feed_total_loss,
                   "borrow": cfg.feed_borrow}
    order = StartOperation(kind="supply_market", ships={"command": [command]}, params=params,
                           labels=["startup", f"startup:feed:{target.good}"])
    text = (f"feed {units} {target.good} ({target.source}) to {target.market}, the maker of {target.material} "
            f"({remaining} still needed); command ship {probe or 'a new probe'}")
    return Action(target.key, text, order)
