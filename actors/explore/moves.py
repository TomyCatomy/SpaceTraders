"""What Explore does with each probe: scout, buy, send on, settle. Each returns the children to spawn."""
from typing import Any

from actors.buy_ships import local_lease
from actors.explore.buying import order_for
from actors.explore.graph import best, candidates, depth_of, gates_of
from actors.explore.leg import ScoutLegState
from actors.explore.state import ExploreState, ProbeRec, Step, SystemRec
from actors.travel import TravelState
from runtime.actor import StepContext
from runtime.state import BaseState


def leg_for(s: ExploreState, p: ProbeRec, forever: bool) -> ScoutLegState:
    leg = ScoutLegState(ship=p.ship, system=p.system, forever=forever)
    p.child, p.step = leg.actor_id, Step.SETTLED if forever else Step.SCOUTING
    return leg


def buy_turn(s: ExploreState, ctx: StepContext, system: str) -> bool:
    """Whether a purchase order may start in `system`: none of ours runs there and no other holds its lease."""
    if any(q.ordering and q.system == system for q in s.fleet.values()):
        return False
    leases = getattr(ctx.supervisor, "leases", None)
    return leases is None or not leases.conflicts(s.actor_id, s.parent_id, {local_lease(system)})


def arrived(s: ExploreState, ctx: StepContext, reader: Any, p: ProbeRec, need: dict[str, int]) -> list[BaseState]:
    """In a system: buy first (once per system, or when `supply` is set), then scout it until its first read is
    complete. A purchase waits for its turn (one order per system at a time)."""
    rec = s.systems[p.system]
    if p.supply or not rec.bought:
        if not buy_turn(s, ctx, p.system):
            s.waiting = f"{p.ship} waits for its purchase turn"
            return []
        order = order_for(s, reader, p, need)
        rec.bought = True
        if order is not None:
            p.ordering, p.child = sum(order.order.values()), order.actor_id
            return [order]
        p.supply, p.supply_for = 0, []
    return [leg_for(s, p, forever=False)]


def settle(s: ExploreState, p: ProbeRec) -> None:
    """The probe stays where it is (scouting for good, with `keep_scouting`)."""
    p.step, p.dest = Step.SETTLED, None


def send(s: ExploreState, p: ProbeRec) -> list[BaseState]:
    """Claim the unclaimed system the probe was bought for, else the best it can reach, and send it there; settle
    it if none is left."""
    paths = candidates(s, p.system)
    target = p.dest if p.dest in paths else best(s, paths)
    if target is None:
        settle(s, p)
        return []
    path = paths[target]
    origin = path[-2] if len(path) > 1 else p.system
    s.systems[target] = SystemRec(system=target, claimed_by=p.ship, depth=depth_of(s, origin) + 1)
    trip = TravelState(ship=p.ship, dest=s.gates[target].gate, dock=False, allow_jump=True, via=gates_of(s, path))
    p.step, p.role, p.target, p.child, p.dest = Step.TRAVELLING, "stay", target, trip.actor_id, None
    return [trip]


def relaunch(s: ExploreState, p: ProbeRec) -> list[BaseState]:
    """A settled probe with no leg running (its leg ended or failed) scouts again, with `keep_scouting`."""
    return [leg_for(s, p, forever=True)] if s.keep_scouting else []
