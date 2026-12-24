"""What finished children tell Explore: a probe arrived, a purchase was made, a leg's system is read."""
from actors.buy_ships import BuyShipsState
from actors.explore.leg import ScoutLegState
from actors.explore.state import MAX_FAILURES, PROBE, SUPPLY_RETRY, ExploreState, ProbeRec, Step
from actors.travel import TravelState
from runtime.actor import StepContext
from runtime.state import BaseState, Status, newly_finished_children


def absorb(s: ExploreState, ctx: StepContext) -> int:
    """Take over the children that finished since the last step; how many."""
    if not s.spawned:
        return 0
    finished = newly_finished_children(s, BaseState, allow_failed=True)
    owners = {p.child: p for p in s.fleet.values() if p.child}
    for child in finished:
        probe = owners.get(child.actor_id)  # None: a leg Explore cancelled itself
        if probe is not None:
            probe.child = None
            _HANDLERS[type(child)](s, ctx, probe, child)
            if probe.removed:
                probe.step = Step.LOST  # taken out by hand: nothing more for it, whatever the child said
    return len(finished)


def _give_up_or(s: ExploreState, probe: ProbeRec, child: BaseState, step: Step) -> None:
    """A failed child: count it against the probe; give the probe up after MAX_FAILURES, else go on at `step`."""
    probe.failures += 1
    probe.note = f"{child.kind} {child.status.lower()}: {child.last_error}"
    s.note(f"{probe.ship}: {probe.note}")
    probe.step = Step.LOST if probe.failures >= MAX_FAILURES else step


def _travelled(s: ExploreState, ctx: StepContext, probe: ProbeRec, trip: TravelState) -> None:
    target = probe.target
    if trip.status is not Status.DONE:
        if target in s.systems and not s.systems[target].reached:
            s.systems.pop(target)  # released: another probe (or this one) may try again
        probe.target = None
        return _give_up_or(s, probe, trip, Step.READY)
    probe.system, probe.target, probe.step = target, None, Step.ARRIVED
    s.systems[target].reached = True
    if not s.systems[target].mapped and target not in s.to_map:
        s.to_map.append(target)


def _ordered(s: ExploreState, ctx: StepContext, probe: ProbeRec, order: BuyShipsState) -> None:
    probe.ordering = 0
    asked = sum(order.order.values())
    for n, bought in enumerate(order.bought):
        dest = probe.supply_for[n] if n < len(probe.supply_for) else None
        s.fleet[bought.symbol] = ProbeRec(ship=bought.symbol, system=probe.system, role="onward", dest=dest)
    s.spent, s.bought = s.spent + order.spent, s.bought + len(order.bought)
    if order.status is not Status.DONE:
        s.note(f"{probe.ship}: purchase {order.status.lower()}: {order.last_error}")
    short = order.status is not Status.DONE or len(order.bought) < asked
    if probe.supply and short and not _outpriced(ctx, probe):
        s.supply_blocked[probe.system] = ctx.clock.now() + SUPPLY_RETRY  # not enough bought: not at once again there
    probe.supply, probe.supply_cap, probe.supply_for = 0, None, []


def _outpriced(ctx: StepContext, probe: ProbeRec) -> bool:
    """Whether the price has risen over the cap: another yard is cheaper now, and this one stays in the choice."""
    if probe.supply_cap is None:
        return False
    prices = ctx.cache.reader.ship_prices(PROBE, system=probe.system)
    return bool(prices) and min(p.purchase_price for p in prices) > probe.supply_cap


def _scouted(s: ExploreState, ctx: StepContext, probe: ProbeRec, leg: ScoutLegState) -> None:
    if leg.status is Status.DONE and not leg.forever:
        probe.step = Step.READY
    elif leg.status is Status.DONE:
        probe.step = Step.SETTLED
    else:
        _give_up_or(s, probe, leg, Step.SETTLED if leg.forever else Step.ARRIVED)


_HANDLERS = {TravelState: _travelled, BuyShipsState: _ordered, ScoutLegState: _scouted}
