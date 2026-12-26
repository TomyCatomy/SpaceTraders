"""What the site actor learns from finished legs, and which legs are due now."""
from datetime import datetime, timedelta

from actors.cyclical import CyclicalState
from actors.deliver import DeliverContractState
from actors.extract import MINE, ExtractCargoState
from actors.extraction.departure import departs_for
from actors.extraction.diversion import free, kept_goods, lapse, learn_delivery, reserve, reserve_held
from actors.extraction.legs import extractor_leg, sell_off_leg, surveyor_leg, transport_leg
from actors.extraction.rates import add_sample, sample_of
from actors.extraction.sale import sale_choice
from actors.extraction.site import SURVEY_VALIDITY, TRANSPORT, SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import MAX_FAILURES, ExtractionState
from actors.extraction.trips import coords_of
from actors.holdroom import max_recent, recent_yields
from actors.market_drop import SellAtMarketState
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
            _learn(s, leg.ship, node, ctx.clock.now().timestamp())
    return bool(legs)


def _ended(s: ExtractionState, now: datetime, leg: CyclicalState) -> None:
    ship = leg.ship
    s.legs.pop(ship, None)
    free(s, ship)
    s.cycles[ship] = s.cycles.get(ship, 0) + 1
    if leg.status is Status.DONE:
        s.ship_failures[ship] = 0
        s.retry_at.pop(ship, None)
        return
    n = s.ship_failures[ship] = s.ship_failures.get(ship, 0) + 1
    s.retry_at[ship] = now + min(timedelta(minutes=30), timedelta(minutes=2 ** (n - 1)))
    s.problems = [*s.problems, f"{ship}: {leg.last_error or leg.status.value}"][-KEEP_RECORDS:]


def _learn(s: ExtractionState, ship: str, node, now: float) -> None:
    if ship in s.extractors() and isinstance(node, (ExtractCargoState, SiteStandState, SellCargoState)):
        s.carried[ship] = {g: n for g, n in node.cargo.items() if n > 0}  # the leg's last node: what stayed aboard
    if isinstance(node, (DeliverContractState, SellAtMarketState)):
        learn_delivery(s, node)
    elif isinstance(node, ExtractCargoState):
        _yields(s, ship, node, now)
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
        trip = {"ship": ship, "site": s.heading.get(ship) or _site_of(s, ship), "sold": node.sold,
                "earned": node.earned, "planned_value": node.planned_value, "jettisoned": node.jettisoned,
                "kept": node.kept, "at": node.location}
        s.trips = [*s.trips, trip][-KEEP_RECORDS:]
        s.trip_count += 1
        s.stopping = s.stopping or (s.max_trips is not None and s.trip_count >= s.max_trips)


def _yields(s: ExtractionState, ship: str, node: ExtractCargoState, now: float) -> None:
    """The extractor's largest single yield of the last hour (none measured: its nominal yield is the reserve)."""
    s.yields[ship] = recent_yields(s.yields.get(ship, []), node.yields, now)
    if best := max_recent(s.yields[ship]):
        s.max_yield[ship] = best
    else:
        s.max_yield.pop(ship, None)


def _site_of(s: ExtractionState, ship: str) -> str | None:
    """The site of an extractor (one selling its own cargo at a sell-here site)."""
    return next((site.waypoint for site in s.sites if ship in site.extractors), None)


def _sold_at(s: ExtractionState, ship: str, location: str | None) -> None:
    if location is not None and ship in s.transports:
        s.location[ship] = location
        if s.heading.get(ship):
            s.sale_point[s.heading[ship]] = location


def due_legs(s: ExtractionState, ctx: StepContext) -> list[CyclicalState]:
    """New legs for the ships whose last one ended: transports when a site holds enough to fill them or has none
    (departure.py), extractors always, surveyors when the site's surveys run low, former stores one sale."""
    for ship in [t for t in s.transports if t not in s.legs]:
        s.heading.pop(ship, None)
    lapse(s, ctx)
    now = ctx.clock.now()
    out = _transport_legs(s, ctx, now)  # first: an extractor's sale choice asks which transports are coming
    for ship in [x for x in s.selling_off if x not in s.legs]:
        out.append(sell_off_leg(s, ship))
        s.selling_off = [x for x in s.selling_off if x != ship]
    for site in s.sites:
        out += [_extractor_leg(s, ctx, site, e) for e in site.extractors if _free(s, e, now)]
        if site.surveyor and site.mode == MINE and _free(s, site.surveyor, now) and _surveys_low(ctx, site, now):
            out.append(surveyor_leg(s, site.surveyor, site))
    s.legs.update({leg.ship: leg.actor_id for leg in out})
    return out


def _extractor_leg(s: ExtractionState, ctx: StepContext, site: SiteSpec, ship: str) -> CyclicalState:
    """The extractor's next cycle; one selling its own cargo also delivers a diverted good (diversion.py)."""
    choice, now = sale_choice(s, ctx, site, ship), ctx.clock.now()
    divert = (reserve if choice.sale != TRANSPORT else reserve_held)(s, ship, now)
    return extractor_leg(s, ship, site, choice, divert, kept_goods(s, now))


def _free(s: ExtractionState, ship: str, now: datetime) -> bool:
    retry = s.retry_at.get(ship)
    return (ship not in s.legs and ship not in s.leaving and ship not in s.unread
            and s.ship_failures.get(ship, 0) < MAX_FAILURES and (retry is None or retry <= now))


def _surveys_low(ctx: StepContext, site: SiteSpec, now: datetime) -> bool:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "survey_count") or not hasattr(ctx.cache, "store_surveys"):
        return False
    return reader.survey_count(waypoint=site.waypoint, valid_at=now + SURVEY_VALIDITY) < site.surveys


def _transport_legs(s: ExtractionState, ctx: StepContext, now: datetime) -> list[CyclicalState]:
    """A leg for each free transport that some site will fill completely on arrival (departure.py)."""
    out, coords = [], coords_of(s, ctx)
    for ship in [t for t in s.transports if _free(s, t, now)]:
        site = departs_for(s, ctx, ship, coords)
        if site is not None:
            s.heading[ship] = site.waypoint
            out.append(transport_leg(s, ship, site, reserve(s, ship, now)))
            s.legs[ship] = out[-1].actor_id  # counted as heading there by the next transport's outlook
    return out
