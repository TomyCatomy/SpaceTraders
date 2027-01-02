"""Which transports are at a site or on their way to load there, and how soon."""
from datetime import timedelta

from actors.extraction.stand import SiteStandState
from actors.extraction.state import ExtractionState
from actors.extraction.trips import coords_of, leg_node, trip_seconds
from actors.sell import SellCargoState
from actors.sequence import SequenceState
from actors.supply import free_room
from runtime.actor import StepContext


def coming(s: ExtractionState, ctx: StepContext, ship: str) -> int:
    """The room of a transport still on its way to load, or loading (not one that left to sell)."""
    leg = s.legs.get(ship)
    state = ctx.supervisor.get(leg) if leg and ctx.supervisor is not None else None
    if state is None or state.finished or any(isinstance(n, (SellCargoState, SequenceState))
                                              for n in state.active_path()):
        return 0
    node = leg_node(s, ctx, ship)
    if isinstance(node, SiteStandState) and node.cargo_capacity:
        return max(0, free_room(node))
    return max(0, s.capacity.get(ship, 0) - sum(s.cargo.get(ship, {}).values()))


def due_within(s: ExtractionState, ctx: StepContext, site: str, within: timedelta) -> bool:
    """Whether a transport with room is at `site` or arrives there within `within`."""
    return any(s.heading.get(t) == site and coming(s, ctx, t) > 0 and _eta(s, ctx, t, site) <= within
               for t in s.transports)


def _eta(s: ExtractionState, ctx: StepContext, ship: str, site: str) -> timedelta:
    """Until `ship` reaches `site`: the rest of the hop it flies, then the trip from that hop's end."""
    node = leg_node(s, ctx, ship)
    if isinstance(node, SiteStandState) and node.ready:
        return timedelta()
    reader, left, start = getattr(ctx.cache, "reader", None), timedelta(), s.location.get(ship)
    cached = reader.ship(ship) if reader is not None and hasattr(reader, "ship") else None
    if cached is not None:
        nav = cached.value.nav
        start = nav.waypointSymbol
        if nav.status == "IN_TRANSIT":
            start = nav.route.destination.symbol
            left = max(timedelta(), nav.route.arrival - ctx.clock.now())
    return left + timedelta(seconds=trip_seconds(s, coords_of(s, ctx), s.speed.get(ship, 1), start, site))
