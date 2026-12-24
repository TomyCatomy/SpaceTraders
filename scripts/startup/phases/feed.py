"""FEED: keep the gate materials' makers supplied with their inputs, a window's worth at a time (never a burst)."""
from scripts.startup.actions import Action, wait
from scripts.startup.api import SlotEntry, StartOperation
from scripts.startup.config import StartupConfig
from scripts.startup.experiment import held_market
from scripts.startup.feed_needs import feed_needs, loss_cap
from scripts.startup.feeders import FEED_LABEL
from scripts.startup.fleet import FEEDERS
from scripts.startup.observe import Observation
from scripts.startup.phases.feed_crew import give_back, more, price_of
from scripts.startup.phases.feed_pause import glutted, paused, priced_out, stop_losses, supply_of
from scripts.startup.phases.traders import trades_waiting
from scripts.startup.plan import EXTRACT, SUPPLY_ORDER, Feed, feed_source, feed_targets, feed_units
from scripts.startup.progress import Phase, Progress

FEEDING = (Phase.EXTRACTION, Phase.GATE)


def feed(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    With a plan and the gate unfinished, one `supply_market` operation per feed target (`plan.feed_targets`: the whole
    supply chain) that is not running and was not started in the last `feed_retry` seconds, scarcest first and on a
    tie the nearest to the gate; an input its maker has plenty of (HIGH or more) is fed only while a load still pays
    (`feed_pause.py`, which also stops running ones buying at a loss). Raw inputs are mined, with buying to supplement
    the mining (`plan.feed_source`); what is bought is under the loss caps (`feed_loss_per_unit`, `feed_total_loss`)
    with `feed_borrow` pool ships as buyers. Its command ship is a free feeder, else one more (`feed_crew.py`: while
    an input is LIMITED or SCARCE their number is not capped). At most one command is given per tick: two would take
    the same ship, or both buy one (one buyer at a time).
    """
    if phase not in FEEDING or progress.plan is None or obs.gate_needs is None or obs.gate_complete:
        return []
    running = {(s.market, s.good) for s in obs.of_kind("supply_plan")}
    held = held_market(progress, cfg)  # the feeding test (experiment.py)
    needs = feed_needs(obs, progress, cfg)
    wanted = [t for t in feed_targets(progress.plan, obs.chain, obs.chain_makers, needs) if t.market != held]
    targets = sorted(wanted, key=lambda t: (_level(obs, t), t.depth, t.key in progress.attempts,
                                            progress.attempts.get(t.key, obs.now)))
    waiting = [t for t in targets if (t.market, t.good) not in running and _startable(obs, progress, cfg, t)]
    back = give_back(obs, progress, cfg, any(_scarce(obs, t) for t in waiting), len(waiting))
    returning = {a.returned for a in back}
    started = []
    for target in targets:
        since = progress.since(target.key, obs.now)
        if (target.market, target.good) in running or (since is not None and since < cfg.feed_retry):
            continue
        action = _start(obs, progress, cfg, target, returning)
        if action.command is None or all(a.command is None for a in started):
            started.append(action)
    return stop_losses(obs, progress, cfg) + back + started


def _level(obs: Observation, target: Feed) -> int:
    """How well the maker fed is supplied with the input (SUPPLY_ORDER; unknown counts as MODERATE)."""
    supply = supply_of(obs, target.market, target.good)
    return SUPPLY_ORDER.index(supply if supply in SUPPLY_ORDER else "MODERATE")


def _scarce(obs: Observation, target: Feed) -> bool:
    return _level(obs, target) < SUPPLY_ORDER.index("MODERATE")


def _source(obs: Observation, cfg: StartupConfig, target: Feed) -> str | None:
    return feed_source(target, target.good in obs.mined, obs.traders.get(target.good, {}), cfg.gate_pause_supply)


def _startable(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed) -> bool:
    source = _source(obs, cfg, target)
    return source is not None and _refused(obs, progress, cfg, target, source, cfg.feed_units_max, None) is None


def _cap(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed) -> int:
    """What this feed may lose a unit: nothing into a maker that has plenty."""
    return 0 if glutted(obs, target.market, target.good) else loss_cap(obs, progress, cfg, target.material)


def _refused(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed, source: str, units: int,
             ship: str | None) -> Action | None:
    market, good = target.market, target.good
    return paused(obs, market, good, source, units, ship) or priced_out(
        obs, market, good, source, units, ship, _cap(obs, progress, cfg, target))


def _start(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed, returning: set) -> Action:
    source = _source(obs, cfg, target)
    if source is None:
        return wait(target.key, f"feed {target.good} to {target.market}: not mined yet and no market sells it")
    remaining = obs.gate_needs[target.material]
    units = feed_units(target, remaining, progress.plan, obs.now, cfg.gate_hours, cfg.feed_window, cfg.feed_units_max)
    ship = next((s for s in obs.free(FEEDERS) if s not in returning), None)
    held_back = _refused(obs, progress, cfg, target, source, units, ship)
    if held_back is not None:
        return held_back
    command = SlotEntry(ship=ship) if ship is not None else more(obs, progress, cfg, target, _scarce(obs, target))
    if isinstance(command, Action):
        return command
    ship = getattr(command, "ship", None)
    params = {"market": target.market, "good": target.good, "units": units, "source": source,
              "route_trade": cfg.route_trade}
    if source != EXTRACT:
        params |= {"max_loss_per_unit": _cap(obs, progress, cfg, target), "max_total_loss": cfg.feed_total_loss,
                   "borrow": 0 if trades_waiting(obs) else cfg.feed_borrow}
    order = StartOperation(kind="supply_market", ships={"command": [command]}, params=params,
                           labels=["startup", f"{FEED_LABEL}{target.good}"])
    text = (f"feed {units} {target.good} ({source}) to {target.market}, down the chain of {target.material} "
            f"({remaining} still needed); command ship {ship or 'a new shuttle'}")
    return Action(target.key, text, order, wants=price_of(obs, cfg) if ship is None else 0)
