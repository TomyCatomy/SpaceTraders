"""What Explore does with each probe: scout, buy, send on, settle. Each returns the children to spawn."""
from typing import Any

from actors.buy_ships import local_lease
from actors.explore.buying import order_for
from actors.explore.graph import best, candidates, depth_of, gates_of
from actors.explore.leg import ScoutLegState
from actors.explore.mapping import unmapped
from actors.explore.state import ExploreState, ProbeRec, Step, SystemRec
from actors.explore.yards import beeline
from actors.travel import TravelState
from runtime.actor import StepContext
from runtime.state import BaseState


def leg_for(s: ExploreState, p: ProbeRec, forever: bool, yards: list[str] | None = None) -> ScoutLegState:
    leg = ScoutLegState(ship=p.ship, system=p.system, forever=forever, yards=yards,
                        refresh=s.round_every(), reread=s.target_age())
    p.child, p.step = leg.actor_id, Step.SETTLED if forever else Step.SCOUTING
    return leg


def buy_turn(s: ExploreState, ctx: StepContext, system: str) -> bool:
    """Whether a purchase order may start in `system`: none of ours runs there and no other holds its lease."""
    if any(q.ordering and q.system == system for q in s.fleet.values()):
        return False
    leases = getattr(ctx.supervisor, "leases", None)
    return leases is None or not leases.conflicts(s.actor_id, s.parent_id, {local_lease(system)})


def arrived(s: ExploreState, ctx: StepContext, reader: Any, p: ProbeRec) -> list[BaseState]:
    """In a system: place the order it was given (`supply`); else first read its shipyard's price (`beeline`); else
    scout it until its first read is complete. A purchase waits for its turn (one order per system at a time)."""
    rec = s.systems[p.system]
    if p.supply and not buy_turn(s, ctx, p.system):
        s.waiting = f"{p.ship} waits for its purchase turn"
        return []
    if not p.supply and (yards := beeline(s, reader, p)):
        rec.yards_read, p.pricing = True, True
        return [leg_for(s, p, forever=False, yards=yards)]
    rec.bought = True
    order = order_for(s, p)
    if order is None:
        return [leg_for(s, p, forever=False)]
    p.ordering, p.child = p.supply, order.actor_id
    return [order]


def settle(s: ExploreState, p: ProbeRec) -> None:
    """The probe stays where it is (scouting for good, with `keep_scouting`)."""
    p.step, p.dest = Step.SETTLED, None


def send(s: ExploreState, p: ProbeRec) -> list[BaseState]:
    """Claim the unclaimed system the probe was bought for, else the best it can reach, and send it there; settle
    it if none is left (with systems still to map, it waits instead: there may be one)."""
    paths = candidates(s, p.system)
    target = p.dest if p.dest in paths else best(s, paths)
    if target is None:
        if not unmapped(s):
            settle(s, p)
        return []
    path = paths[target]
    origin = path[-2] if len(path) > 1 else p.system
    s.systems[target] = SystemRec(system=target, claimed_by=p.ship, depth=depth_of(s, origin) + 1)
    trip = TravelState(ship=p.ship, dest=s.gates[target].gate, dock=False, allow_jump=True, via=gates_of(s, path))
    p.step, p.role, p.target, p.child, p.dest = Step.TRAVELLING, "stay", target, trip.actor_id, None
    return [trip]


async def retune(s: ExploreState, ctx: StepContext) -> None:
    """Cancel the lasting legs with another round interval (`reread_age` changed, or stored before it): `relaunch`;
    and those of probes taken out by hand, which would otherwise never let go of them."""
    age = s.round_every()
    running = [] if ctx.supervisor is None else ctx.supervisor.running()
    legs = {a.actor_id: a for a in running if isinstance(a, ScoutLegState)}
    for p in s.fleet.values():
        leg = legs.get(p.child)
        if leg is not None and leg.forever and (p.removed or (leg.refresh, leg.reread) != (age, s.target_age())):
            await ctx.supervisor.cancel(p.child)
            p.child = None


def relaunch(s: ExploreState, p: ProbeRec) -> list[BaseState]:
    """A settled probe with no leg running (its leg ended or failed) scouts again, with `keep_scouting`."""
    return [leg_for(s, p, forever=True)] if s.keep_scouting else []
