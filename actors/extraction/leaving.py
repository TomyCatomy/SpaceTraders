"""Ships leaving the extraction (or moving to another site): once their leg has ended they go, in the RUN step."""
from datetime import timedelta

from actors.extraction.presence import due_within
from actors.extraction.sale import hauls
from actors.extraction.site import TRANSPORT, SiteSpec
from actors.extraction.stand import SiteRole
from actors.extraction.state import ExtractionState
from actors.extraction.transfers import stand_node
from runtime.actor import StepContext

KEEP_RECORDS = 20
DUE_GRACE = timedelta(seconds=60)  # a transport this close is waited for


def settle_leaving(s: ExtractionState) -> list[str]:
    """Ships in `leaving` without a running leg: moved to their new site, or dropped from every role (their lease
    goes with this step's commit). Returns the ships that left."""
    left = []
    for ship, target in [(x, t) for x, t in s.leaving.items()
                         if x not in s.legs and x not in s.selling_off]:
        del s.leaving[ship]
        if target is None:
            _drop(s, ship)
            left.append(ship)
        else:
            _move(s, ship, target)
    s.released = [*s.released, *left][-KEEP_RECORDS:]
    return left


def _drop(s: ExtractionState, ship: str) -> None:
    s.transports = [t for t in s.transports if t != ship]
    for site in s.sites:
        _out_of(site, ship)
    s.borrowed = [b for b in s.borrowed if b != ship]
    for record in (s.cargo, s.heading, s.location, s.retry_at, s.ship_failures, s.capacity, s.speed):
        record.pop(ship, None)


def _out_of(site: SiteSpec, ship: str) -> None:
    site.extractors = [e for e in site.extractors if e != ship]
    site.retiring = [r for r in site.retiring if r != ship]
    site.surveyor = None if site.surveyor == ship else site.surveyor


def _move(s: ExtractionState, ship: str, waypoint: str) -> None:
    target = s.site_of(waypoint)
    for site in s.sites:
        if site is not target:
            _out_of(site, ship)
    if target is not None and ship not in target.extractors:
        target.extractors = [*target.extractors, ship]


def stand_bys_to_release(s: ExtractionState, ctx: StepContext) -> list[str]:
    """Leaving transports still waiting to load (they go selling what they hold; a former store sells next),
    extractors waiting to be emptied at a site that no longer uses transports, and those at a site with a market
    next to it where no transport is at hand (they sell it in their next cycle)."""
    takers = [t for t in s.transports if t in s.leaving and t in s.legs
              and (n := stand_node(s, ctx, t, ready=False)) is not None and n.role is SiteRole.TAKE]
    return takers + [e for site in s.sites for e in site.extractors if _sells_next(s, ctx, site, e)]


def _sells_next(s: ExtractionState, ctx: StepContext, site: SiteSpec, ship: str) -> bool:
    if not hauls(s, site):
        node = stand_node(s, ctx, ship, ready=False)
        return node is not None and node.role is SiteRole.GIVE
    if site.sale != TRANSPORT or not site.sell_at or site.goods:
        return False
    node = stand_node(s, ctx, ship)
    return (node is not None and node.role is SiteRole.GIVE
            and not due_within(s, ctx, site.waypoint, DUE_GRACE))
