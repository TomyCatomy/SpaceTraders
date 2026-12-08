"""What the site actor learns from finished legs, and which legs are due now."""
from datetime import datetime, timedelta

from actors.cyclical import CyclicalState
from actors.extract import MINE, SIPHON, ExtractCargoState
from actors.extraction.legs import extractor_leg, store_leg, surveyor_leg, transport_leg
from actors.extraction.rank import SIPHON_GOODS, Hauler, good_values, keep_values
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import MAX_FAILURES, SURVEY_VALIDITY, ExtractionState, SiteSpec
from actors.extraction.transfers import stand_node
from actors.sell import SellCargoState
from actors.supply import free_room
from runtime.actor import StepContext
from runtime.parts import history
from runtime.state import Status, newly_finished_children

KEEP_RECORDS = 20


def absorb(s: ExtractionState, ctx: StepContext) -> None:
    for leg in newly_finished_children(s, CyclicalState, allow_failed=True):
        _ended(s, ctx.clock.now(), leg)
        for node in history(leg):
            _learn(s, leg.ship, node)


def _ended(s: ExtractionState, now: datetime, leg: CyclicalState) -> None:
    ship = leg.ship
    s.legs.pop(ship, None)
    s.cycles[ship] = s.cycles.get(ship, 0) + 1
    if leg.status is Status.DONE:
        s.ship_failures[ship] = 0
        s.retry_at.pop(ship, None)
        return
    n = s.ship_failures[ship] = s.ship_failures.get(ship, 0) + 1
    s.retry_at[ship] = now + min(timedelta(minutes=30), timedelta(minutes=2 ** (n - 1)))
    s.problems = [*s.problems, f"{ship}: {leg.last_error or leg.status.value}"][-KEEP_RECORDS:]


def _learn(s: ExtractionState, ship: str, node) -> None:
    if isinstance(node, ExtractCargoState):
        s.max_yield[ship] = max(s.max_yield.get(ship, 0), node.max_yield)
    elif isinstance(node, SiteStandState) and node.role is SiteRole.TAKE:
        s.cargo[ship] = dict(node.cargo)
    elif isinstance(node, SellCargoState):
        s.cargo[ship] = dict(node.cargo)
        s.earned += node.earned
        for good, units in node.sold.items():
            s.sold[good] = s.sold.get(good, 0) + units
        trip = {"ship": ship, "site": s.heading.get(ship), "sold": node.sold, "earned": node.earned,
                "planned_value": node.planned_value, "jettisoned": node.jettisoned, "kept": node.kept}
        s.trips = [*s.trips, trip][-KEEP_RECORDS:]
        s.trip_count += 1
        s.stopping = s.stopping or (s.max_trips is not None and s.trip_count >= s.max_trips)


def due_legs(s: ExtractionState, ctx: StepContext) -> list[CyclicalState]:
    """New legs for the ships whose last one ended: extractors and stores always, surveyors when the site's
    surveys run low, transports when a site holds enough to fill them."""
    for ship in [t for t in s.transports if t not in s.legs]:
        s.heading.pop(ship, None)
    now, out = ctx.clock.now(), []
    for site in s.sites:
        out += [extractor_leg(s, e, site, site_values(s, ctx, site)) for e in site.extractors if _free(s, e, now)]
        if site.store and _free(s, site.store, now):
            out.append(store_leg(s, site.store, site))
        if site.surveyor and site.mode == MINE and _free(s, site.surveyor, now) and _surveys_low(ctx, site, now):
            out.append(surveyor_leg(s, site.surveyor, site))
    out += _transport_legs(s, ctx, now)
    s.legs.update({leg.ship: leg.actor_id for leg in out})
    return out


def _free(s: ExtractionState, ship: str, now: datetime) -> bool:
    retry = s.retry_at.get(ship)
    return ship not in s.legs and s.ship_failures.get(ship, 0) < MAX_FAILURES and (retry is None or retry <= now)


def _surveys_low(ctx: StepContext, site: SiteSpec, now: datetime) -> bool:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "survey_count") or not hasattr(ctx.cache, "store_surveys"):
        return False
    return reader.survey_count(waypoint=site.waypoint, valid_at=now + SURVEY_VALIDITY) < site.surveys


def site_values(s: ExtractionState, ctx: StepContext, site: SiteSpec) -> dict[str, float]:
    """The goods worth keeping at the site and their net values per unit (empty without a cache: keep all)."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "system_prices") or s.system is None:
        return {}
    first = s.transports[0] if s.transports else None
    hauler = Hauler(speed=s.speed.get(first, 15), capacity=s.capacity.get(first, 40))
    values = good_values(reader, s.system, site.waypoint, hauler, s.time_value)
    found = list(SIPHON_GOODS) if site.mode == SIPHON else sorted(
        {d for v in reader.surveys(waypoint=site.waypoint, valid_at=ctx.clock.now()) for d in v.deposits})
    return keep_values(values, reader, s.system, found)


def _transport_legs(s: ExtractionState, ctx: StepContext, now: datetime) -> list[CyclicalState]:
    out, served = [], set(s.heading.values())
    for ship in [t for t in s.transports if _free(s, t, now)]:
        site = _site_for(s, ctx, ship, served)
        if site is not None:
            s.heading[ship] = site.waypoint
            served.add(site.waypoint)
            out.append(transport_leg(s, ship, site))
    return out


def _site_for(s: ExtractionState, ctx: StepContext, ship: str, served: set[str]) -> SiteSpec | None:
    """An unserved site whose stock fills the transport's free hold or that is nearly full (its extractors would
    soon wait): nearly full ones first, then the one holding most."""
    room = s.capacity.get(ship, 0) - sum(s.cargo.get(ship, {}).values())
    stocks = [(_stock(s, ctx, site), site) for site in s.sites if site.waypoint not in served]
    due = [(full, units, site) for (units, full), site in stocks if units > 0 and (units >= room or full)]
    return max(due, key=lambda d: d[:2])[2] if due else None


def _stock(s: ExtractionState, ctx: StepContext, site: SiteSpec) -> tuple[int, bool]:
    """Units buffered at the site (the store's, else the waiting extractors') and whether it is nearly full."""
    if site.store is None:
        givers = [n for e in site.extractors if (n := stand_node(s, ctx, e, ready=False)) is not None]
        return sum(sum(n.goods().values()) for n in givers if n.role is SiteRole.GIVE), True
    store = stand_node(s, ctx, site.store, ready=False)
    if store is None or store.role is not SiteRole.STORE:
        return 0, False
    room = max([s.max_yield.get(e, 0) for e in site.extractors] + [1])
    return sum(store.goods().values()), free_room(store) < room
