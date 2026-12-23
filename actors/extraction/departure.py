"""When a transport leaves for a site: once the site will hold enough to fill it completely on arrival."""
from actors.extraction.rates import site_rate
from actors.extraction.sale import hauls, using
from actors.extraction.site import TRANSPORT, SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import MAX_FAILURES, ExtractionState
from actors.extraction.trips import leg_node, trip_seconds
from actors.supply import free_room
from runtime.actor import StepContext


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
    """What the site's extractors hold now, its kept units per second, what they can hold at most, and the free room
    of the transports already heading there. An extractor waiting to be emptied (GIVE) yields nothing more and holds
    only what it has until something takes it."""
    held = sum(aboard(s, ctx, ship, site) for ship in site.extractors)
    giving = {e for e in site.extractors if _giving(s, ctx, e)}
    capacity = sum(s.capacity.get(ship, 0) for ship in site.extractors if ship not in giving)
    capacity += sum(aboard(s, ctx, e, site) for e in giving)
    return {"held": held, "rate": site_rate(s.rates, site, active_extractors(s, site) - giving),
            "capacity": capacity,
            "committed": sum(_room(s, ctx, t) for t in s.transports if s.heading.get(t) == site.waypoint)}


def _giving(s: ExtractionState, ctx: StepContext, ship: str) -> bool:
    node = leg_node(s, ctx, ship)
    return isinstance(node, SiteStandState) and node.role is SiteRole.GIVE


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
    down), most expected first. Failing that, a site no transport is at or heading to: the idle transport waits
    there rather than at its market."""
    room = s.capacity.get(ship, 0) - sum(s.cargo.get(ship, {}).values())
    due, uncovered = [], []
    for site in [x for x in s.sites if hauls(s, x)]:  # others: the extractors sell themselves
        outlook, start = site_outlook(s, ctx, site), s.location.get(ship)
        units, full = expected(outlook, trip_seconds(s, coords, s.speed.get(ship, 1), start, site.waypoint))
        take_all = (full or not site.extractors) and not outlook["committed"] and outlook["held"] > 0
        if room > 0 and (units >= room or take_all):
            due.append((units, site.waypoint, site))
        if room > 0 and active_extractors(s, site) and not any(
                t != ship and t in s.legs and s.heading.get(t) == site.waypoint for t in s.transports):
            uncovered.append((units, site.waypoint, site))
    best = due or uncovered
    return max(best, key=lambda d: d[:2])[2] if best else None
