"""When a transport leaves for a site: once the site will hold enough to fill it completely on arrival."""
from typing import Any

from actors.extract import ExtractCargoState
from actors.extraction.holding import held_in
from actors.extraction.rates import site_rate
from actors.extraction.sale import hauls, using
from actors.extraction.site import TRANSPORT, SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import MAX_FAILURES, ExtractionState
from actors.routing import distance, travel_seconds
from actors.supply import free_room
from actors.trade import cached_coords
from runtime.actor import StepContext


def coords_of(s: ExtractionState, ctx: StepContext) -> dict[str, tuple[int, int]]:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "waypoints") or s.system is None:
        return {}
    return cached_coords(reader, s.system)


def trip_seconds(s: ExtractionState, coords: dict, speed: int, start: str | None, dest: str) -> int:
    """The ship's one-way trip, BURN where the actor may burn (the shorter estimate: fewer units expected on
    arrival); 0 where a waypoint is not known."""
    if start not in coords or dest not in coords or start == dest:
        return 0
    mode = "BURN" if s.burn else "CRUISE"
    return travel_seconds(distance(coords[start], coords[dest]), max(1, speed), mode)


def leg_node(s: ExtractionState, ctx: StepContext, ship: str) -> Any | None:
    """The ship's running leg's innermost node that knows its hold (an extraction or a stand-by)."""
    leg = s.legs.get(ship)
    state = ctx.supervisor.get(leg) if leg and ctx.supervisor is not None else None
    if state is None or state.finished:
        return None
    nodes = [n for n in state.active_path() if isinstance(n, (ExtractCargoState, SiteStandState))]
    return nodes[-1] if nodes else None


def aboard(s: ExtractionState, ctx: StepContext, ship: str | None, site: SiteSpec | None = None) -> int:
    """Units aboard a ship's leg node a transport would take. At a site whose default seller (as of its latest leg)
    is not the transport, only the goods with an own transport mode: the rest the extractors sell themselves."""
    node = leg_node(s, ctx, ship) if ship else None
    own = site is not None and using(s, site) != TRANSPORT
    hauled = {g for g, m in site.goods.items() if m == TRANSPORT} if own else None
    return 0 if node is None else sum(n for g, n in node.cargo.items()
                                      if g not in node.keep and (hauled is None or g in hauled))


def active_extractors(s: ExtractionState, site: SiteSpec) -> set[str]:
    return {e for e in site.extractors if s.ship_failures.get(e, 0) < MAX_FAILURES and e not in s.leaving}


def site_outlook(s: ExtractionState, ctx: StepContext, site: SiteSpec) -> dict[str, float]:
    """What the site holds now (store, retiring stores and extractors), its kept units per second, what it can hold
    at most, and the free room of the transports already heading there. An extractor waiting to be emptied (GIVE)
    yields nothing more and holds only what it has until something takes it."""
    store = [site.store] if site.store and _parked(s, ctx, site.store) else []
    held = sum(aboard(s, ctx, ship, site) for ship in [*store, *site.retiring, *site.extractors]) - held_in(s, site)
    giving = {e for e in site.extractors if _giving(s, ctx, e)}
    capacity = sum(s.capacity.get(ship, 0) for ship in [*store, *site.extractors] if ship not in giving)
    capacity += sum(aboard(s, ctx, e, site) for e in giving) - held_in(s, site)
    return {"held": held, "rate": site_rate(s.rates, site, active_extractors(s, site) - giving),
            "capacity": capacity,
            "committed": sum(_room(s, ctx, t) for t in s.transports if s.heading.get(t) == site.waypoint)}


def _giving(s: ExtractionState, ctx: StepContext, ship: str) -> bool:
    node = leg_node(s, ctx, ship)
    return isinstance(node, SiteStandState) and node.role is SiteRole.GIVE


def _parked(s: ExtractionState, ctx: StepContext, ship: str) -> bool:
    node = leg_node(s, ctx, ship)
    return isinstance(node, SiteStandState) and node.role is SiteRole.STORE


def _room(s: ExtractionState, ctx: StepContext, ship: str) -> int:
    node = leg_node(s, ctx, ship)
    if isinstance(node, SiteStandState):
        return max(0, free_room(node))
    return max(0, s.capacity.get(ship, 0) - sum(s.cargo.get(ship, {}).values()))


def expected(outlook: dict[str, float], seconds: float) -> tuple[float, bool]:
    """Units left for one more transport arriving in `seconds`, and whether the site will be full by then."""
    total = outlook["held"] + outlook["rate"] * seconds
    full = total >= outlook["capacity"] > 0
    return min(total, outlook["capacity"] or total) - outlook["committed"], full


def departs_for(s: ExtractionState, ctx: StepContext, ship: str, coords: dict) -> SiteSpec | None:
    """The site whose expected units on arrival fill the transport's free hold completely (or that will be full by
    then, with no other transport heading there and something to take; or a site without extractors, being wound
    down: whatever is left in its stores), most expected first."""
    room = s.capacity.get(ship, 0) - sum(s.cargo.get(ship, {}).values())
    due = []
    for site in [x for x in s.sites if hauls(s, x)]:  # others: the extractors sell themselves
        outlook, start = site_outlook(s, ctx, site), s.location.get(ship)
        units, full = expected(outlook, trip_seconds(s, coords, s.speed.get(ship, 1), start, site.waypoint))
        take_all = (full or not site.extractors) and not outlook["committed"] and outlook["held"] > 0
        if room > 0 and (units >= room or take_all):
            due.append((units, site.waypoint, site))
    return max(due, key=lambda d: d[:2])[2] if due else None
