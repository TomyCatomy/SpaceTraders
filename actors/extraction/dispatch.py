"""What the site actor learns from finished legs, and which legs are due now."""
from datetime import datetime, timedelta

from actors.cyclical import CyclicalState
from actors.extract import MINE, SIPHON, ExtractCargoState
from actors.extraction.departure import coords_of, departs_for
from actors.extraction.legs import extractor_leg, store_leg, surveyor_leg, transport_leg
from actors.extraction.rank import SIPHON_GOODS, Hauler, good_values, keep_values
from actors.extraction.rates import add_sample, sample_of
from actors.extraction.site import SURVEY_VALIDITY, SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import MAX_FAILURES, ExtractionState
from actors.sell import SellCargoState
from runtime.actor import StepContext
from runtime.parts import history
from runtime.state import Status, newly_finished_children

KEEP_RECORDS = 20


def absorb(s: ExtractionState, ctx: StepContext) -> bool:
    """Learn from the legs that ended since the last step; True if any did."""
    legs = newly_finished_children(s, CyclicalState, allow_failed=True)
    for leg in legs:
        _ended(s, ctx.clock.now(), leg)
        for node in history(leg):
            _learn(s, leg.ship, node)
    return bool(legs)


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
        add_sample(s.rates, ship, sample_of(node))
        s.site_goods[node.at] = sorted(set(s.site_goods.get(node.at, [])) | set(node.extracted))
    elif isinstance(node, SiteStandState) and node.role is SiteRole.TAKE:
        s.cargo[ship] = dict(node.cargo)
    elif isinstance(node, SellCargoState):
        s.cargo[ship] = dict(node.cargo)
        _sold_at(s, ship, node.location)
        s.earned += node.earned
        for good, units in node.sold.items():
            s.sold[good] = s.sold.get(good, 0) + units
        trip = {"ship": ship, "site": s.heading.get(ship), "sold": node.sold, "earned": node.earned,
                "planned_value": node.planned_value, "jettisoned": node.jettisoned, "kept": node.kept}
        s.trips = [*s.trips, trip][-KEEP_RECORDS:]
        s.trip_count += 1
        s.stopping = s.stopping or (s.max_trips is not None and s.trip_count >= s.max_trips)


def _sold_at(s: ExtractionState, ship: str, location: str | None) -> None:
    if location is not None:
        s.location[ship] = location
        if s.heading.get(ship):
            s.sale_point[s.heading[ship]] = location


def due_legs(s: ExtractionState, ctx: StepContext) -> list[CyclicalState]:
    """New legs for the ships whose last one ended: extractors and stores always, surveyors when the site's
    surveys run low, transports when a site holds enough to fill them."""
    for ship in [t for t in s.transports if t not in s.legs]:
        s.heading.pop(ship, None)
    now, out = ctx.clock.now(), []
    for site in s.sites:
        values, keep_above = site_values(s, ctx, site)
        out += [extractor_leg(s, e, site, values, keep_above) for e in site.extractors if _free(s, e, now)]
        if site.store and _free(s, site.store, now):
            out.append(store_leg(s, site.store, site))
        if site.surveyor and site.mode == MINE and _free(s, site.surveyor, now) and _surveys_low(ctx, site, now):
            out.append(surveyor_leg(s, site.surveyor, site))
    out += _transport_legs(s, ctx, now)
    s.legs.update({leg.ship: leg.actor_id for leg in out})
    return out


def _free(s: ExtractionState, ship: str, now: datetime) -> bool:
    retry = s.retry_at.get(ship)
    return (ship not in s.legs and ship not in s.leaving and ship not in s.unread
            and s.ship_failures.get(ship, 0) < MAX_FAILURES and (retry is None or retry <= now))


def _surveys_low(ctx: StepContext, site: SiteSpec, now: datetime) -> bool:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "survey_count") or not hasattr(ctx.cache, "store_surveys"):
        return False
    return reader.survey_count(waypoint=site.waypoint, valid_at=now + SURVEY_VALIDITY) < site.surveys


def site_values(s: ExtractionState, ctx: StepContext, site: SiteSpec) -> tuple[dict[str, float], float]:
    """The goods worth keeping at the site and their net values per unit (empty without a cache: keep all), and the
    least value per unit kept (`SiteSpec.keep_above`, over the goods the site is known to yield)."""
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "system_prices") or s.system is None:
        return {}, 0.0
    first = s.transports[0] if s.transports else None
    hauler = Hauler(speed=s.speed.get(first, 15), capacity=s.capacity.get(first, 40))
    values = good_values(reader, s.system, site.waypoint, hauler, s.time_value)
    found = set(SIPHON_GOODS) if site.mode == SIPHON else {
        d for v in reader.surveys(waypoint=site.waypoint, valid_at=ctx.clock.now()) for d in v.deposits}
    found |= set(s.site_goods.get(site.waypoint, []))
    kept = keep_values(values, reader, s.system, sorted(found))
    return kept, site.keep_above({g: v for g, v in kept.items() if g in found}, s.min_value_share)


def _transport_legs(s: ExtractionState, ctx: StepContext, now: datetime) -> list[CyclicalState]:
    """A leg for each free transport that some site will fill completely on arrival (departure.py)."""
    out, coords = [], coords_of(s, ctx)
    for ship in [t for t in s.transports if _free(s, t, now)]:
        site = departs_for(s, ctx, ship, coords)
        if site is not None:
            s.heading[ship] = site.waypoint
            out.append(transport_leg(s, ship, site))
            s.legs[ship] = out[-1].actor_id  # counted as heading there by the next transport's outlook
    return out
