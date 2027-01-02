"""What finished children tell Explore: a probe arrived, a purchase was made, a leg's system is read."""
from typing import Any

from actors.buy_ships import BuyShipsState
from actors.explore.leg import ScoutLegState
from actors.explore.listings import ListingsState
from actors.explore.state import MAX_FAILURES, PROBE, SUPPLY_RETRY, ExploreState, ProbeRec, Step
from actors.travel import TravelState
from runtime.actor import StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Status, newly_finished_children


def absorb(s: ExploreState, ctx: StepContext) -> int:
    """Take over the children that finished since the last step, and any whose end was missed; how many."""
    finished = newly_finished_children(s, BaseState, allow_failed=True) if s.spawned else []
    owners = {p.child: p for p in s.fleet.values() if p.child}
    for child in finished:
        if isinstance(child, ListingsState):
            s.unlisted += child.failed
        probe = owners.get(child.actor_id)  # None: a leg Explore cancelled itself
        if probe is not None:
            _take(s, ctx, probe, child)
    if s.listing_child is not None and (s.listing_child not in s.children
                                        or any(c.actor_id == s.listing_child for c in finished)):
        s.listing_child, s.goods_at = None, None  # score what it read
    return len(finished) + _recover(s, ctx)


def _take(s: ExploreState, ctx: StepContext, probe: ProbeRec, child: BaseState) -> bool:
    """Apply a finished child to its probe. False (the probe keeps it, for `_recover` to try again): another actor
    holds a probe it bought."""
    if isinstance(child, BuyShipsState) and any(_taken(s, ctx, b.symbol) for b in child.bought):
        return False
    probe.child = None
    _HANDLERS[type(child)](s, ctx, probe, child)
    if probe.removed:
        probe.step = Step.LOST  # taken out by hand: nothing more for it, whatever the child said
    return True


def _taken(s: ExploreState, ctx: StepContext, ship: str) -> bool:
    leases = getattr(ctx.supervisor, "leases", None)
    return leases is not None and bool(leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)}))


def _recover(s: ExploreState, ctx: StepContext) -> int:
    """Probes whose child is no longer waited for (an earlier version dropped finished children): apply its stored
    outcome, or read the probe again where the ship is not where the outcome would have it, or nothing is stored."""
    lost = [p for p in s.fleet.values() if p.child and p.child not in s.children]
    taken = 0
    for probe in lost:
        child = ctx.supervisor.store.get(probe.child)
        if child is None or (child.finished and _moved(ctx, probe, child)):
            _read_again(s, probe)
            taken += 1
        elif child.finished:
            taken += _take(s, ctx, probe, child)
    return taken


def _system_of(reader: Any, ship: str) -> str | None:
    """The system the cache has the ship in (or flying to)."""
    cached = reader.ship(ship)
    if cached is None:
        return None
    nav = cached.value.nav
    return nav.route.destination.systemSymbol if nav.status == "IN_TRANSIT" else nav.systemSymbol


def _moved(ctx: StepContext, probe: ProbeRec, child: BaseState) -> bool:
    if isinstance(child, BuyShipsState):
        return False  # the buyer's own place does not matter to what it bought
    arrived = isinstance(child, TravelState) and child.status is Status.DONE
    return _system_of(ctx.cache.reader, probe.ship) not in (None, probe.target if arrived else probe.system)


def _read_again(s: ExploreState, probe: ProbeRec) -> None:
    """Forget the record: the next plan reads where the ship is and starts it there."""
    if probe.target in s.systems and not s.systems[probe.target].reached:
        s.systems.pop(probe.target)
    s.fleet.pop(probe.ship)
    if probe.removed:
        return
    s.probes += [probe.ship] if probe.ship not in s.probes else []
    s.note(f"{probe.ship}: {probe.step.lower()} outcome lost: reading it again")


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
        dest = (probe.supply_for[n] or None) if n < len(probe.supply_for) else None  # "": given up (`reclaim.py`)
        if bought.symbol in s.fleet:
            continue
        if _system_of(ctx.cache.reader, bought.symbol) not in (None, probe.system):  # flown off since
            s.probes += [bought.symbol] if bought.symbol not in s.probes else []
            continue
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
    probe.pricing = False
    if leg.status is Status.DONE and leg.yards is not None:
        probe.step = Step.ARRIVED  # the price is read: buy if wanted, then scout
    elif leg.status is Status.DONE and not leg.forever:
        probe.step = Step.READY
    elif leg.status is Status.DONE:
        probe.step = Step.SETTLED
    else:
        _give_up_or(s, probe, leg, Step.SETTLED if leg.forever else Step.ARRIVED)


_HANDLERS = {TravelState: _travelled, BuyShipsState: _ordered, ScoutLegState: _scouted}
