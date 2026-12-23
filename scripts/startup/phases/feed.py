"""FEED: keep the gate materials' makers supplied with their inputs, a window's worth at a time (never a burst)."""
from runtime.control import BuyDetail, BuyEntry, SlotEntry, StartOperation
from scripts.startup.actions import Action, wait
from scripts.startup.config import SHUTTLE, StartupConfig
from scripts.startup.experiment import held_market
from scripts.startup.feeders import FEED_LABEL
from scripts.startup.fleet import FEEDERS
from scripts.startup.observe import Observation
from scripts.startup.plan import EXTRACT, SUPPLY_ORDER, Feed, feed_source, feed_targets, feed_units
from scripts.startup.progress import Phase, Progress

FEEDING = (Phase.EXTRACTION, Phase.GATE)


def feed(obs: Observation, progress: Progress, cfg: StartupConfig, phase: Phase) -> list[Action]:
    """
    With a plan and the gate unfinished, one `supply_market` operation per feed target (`plan.feed_targets`) that is
    not running and was not started in the last `feed_retry` seconds, scarcest first; an input its maker has plenty
    of (HIGH or more) is left alone. Raw inputs are mined, with buying to supplement
    the mining (`plan.feed_source`); what is bought is under the loss caps (`feed_loss_per_unit`, `feed_total_loss`)
    with `feed_borrow` pool ships as buyers. Its command ship is one of `feed_haulers` light shuttles bought for this
    (it needs a hold); with all of them busy the feed waits, and the longest waiting goes first. At most one is
    started per tick: two would take the same shuttle, or both buy one (one buyer at a time).
    """
    if phase not in FEEDING or progress.plan is None or obs.gate_needs is None or obs.gate_complete:
        return []
    running = {(s.market, s.good) for s in obs.of_kind("supply_plan")}
    actions = []
    held = held_market(progress, cfg)  # the feeding test (experiment.py)
    wanted = [t for t in feed_targets(progress.plan, obs.chain)
              if t.market != held and _level(obs, t) < SUPPLY_ORDER.index("HIGH")]
    targets = sorted(wanted, key=lambda t: (_level(obs, t), t.key in progress.attempts,
                                            progress.attempts.get(t.key, obs.now)))
    for target in targets:
        since = progress.since(target.key, obs.now)
        if (target.market, target.good) in running or (since is not None and since < cfg.feed_retry):
            continue
        action = _start(obs, progress, cfg, target)
        if action.command is None or all(a.command is None for a in actions):
            actions.append(action)
    return actions


def _level(obs: Observation, target: Feed) -> int:
    """How well the maker fed is supplied with the input (SUPPLY_ORDER; unknown counts as MODERATE)."""
    supply = obs.traders.get(target.good, {}).get(target.market, (False, None))[1]
    return SUPPLY_ORDER.index(supply if supply in SUPPLY_ORDER else "MODERATE")


def _start(obs: Observation, progress: Progress, cfg: StartupConfig, target: Feed) -> Action:
    source = feed_source(target, target.good in obs.mined, obs.traders.get(target.good, {}), cfg.gate_pause_supply)
    if source is None:
        return wait(target.key, f"feed {target.good} to {target.market}: not mined yet and no market sells it")
    remaining = obs.gate_needs.get(target.material, 0)
    if remaining <= 0:
        return wait(target.key, f"feed {target.good} to {target.market}: {target.material} is complete")
    units = feed_units(target, remaining, progress.plan, obs.now, cfg.gate_hours, cfg.feed_window, cfg.feed_units_max)
    ship = next(iter(obs.free(FEEDERS)), None)
    command = SlotEntry(ship=ship) if ship is not None else _buy_hauler(obs, cfg, target)
    if isinstance(command, Action):
        return command
    params = {"market": target.market, "good": target.good, "units": units, "source": source}
    if source != EXTRACT:
        params |= {"max_loss_per_unit": cfg.feed_loss_per_unit, "max_total_loss": cfg.feed_total_loss,
                   "borrow": cfg.feed_borrow}
    order = StartOperation(kind="supply_market", ships={"command": [command]}, params=params,
                           labels=["startup", f"{FEED_LABEL}{target.good}"])
    text = (f"feed {units} {target.good} ({source}) to {target.market}, the maker of {target.material} "
            f"({remaining} still needed); command ship {ship or 'a new shuttle'}")
    return Action(target.key, text, order)


def _buy_hauler(obs: Observation, cfg: StartupConfig, target: Feed) -> BuyEntry | Action:
    """The order for another feed shuttle, or why the feed waits."""
    why = None
    if len(obs.classes().get(FEEDERS, [])) >= cfg.feed_haulers:
        why = "the feed shuttles are busy"
    elif obs.of_kind("buy_ships") or obs.pending("supply_market"):
        why = "a ship is being bought"
    else:
        why = _unaffordable(obs, cfg)
    if why is not None:
        return wait(target.key, f"feed {target.good} to {target.market}: {why}")
    return BuyEntry(buy=BuyDetail(type=SHUTTLE, credit_reserve=cfg.contract_reserve))


def _unaffordable(obs: Observation, cfg: StartupConfig) -> str | None:
    """Why a shuttle cannot be paid for: the cash, or what the budget has free of other claims. An order it refused
    would only fail the feed."""
    price = obs.prices.get(SHUTTLE) or cfg.price_estimates.get(SHUTTLE, 0)
    if (obs.credits or 0) < cfg.contract_reserve + price:
        return f"no shuttle for it, credits {obs.credits}"
    room = None if obs.ship_room is None else obs.ship_room(cfg.contract_reserve)
    if room is not None and room < price:
        return f"no shuttle for it, the budget holds it back: {room} credits free of other claims, price {price}"
    return None
