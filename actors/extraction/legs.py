"""The legs: one cyclical actor per ship and cycle, built for its role at a site."""
from uuid import uuid4

from actors.cyclical import CyclicalState, Prepare
from actors.extract import ExtractCargoState
from actors.extraction.diversion import deliver_for
from actors.extraction.diversion_model import Diversion
from actors.extraction.holding import kept_of
from actors.extraction.sale import SaleChoice
from actors.extraction.site import BEST, HERE, SURVEY_VALIDITY, TRANSPORT, SiteSpec
from actors.extraction.stand import SiteRole, SiteStandState
from actors.extraction.state import ExtractionState
from actors.sell import SellCargoState
from actors.sequence import SequenceState
from actors.survey import SurveyState
from actors.travel import TravelState


def _cycle(s: ExtractionState, ship: str, **parts) -> CyclicalState:
    first = s.cycles.get(ship, 0) == 0
    return CyclicalState(actor_id=uuid4().hex, ship=ship, prepare=Prepare.INIT if first else Prepare.RESET, **parts)


def _stand(s: ExtractionState, ship: str, site: SiteSpec, role: SiteRole) -> SiteStandState:
    return SiteStandState(ship=ship, at=site.waypoint, role=role, supplier=s.actor_id, burn=s.burn,
                          time_value=s.time_value)


def _trip(s: ExtractionState, ship: str, site: SiteSpec) -> TravelState:
    """To the site, with FUEL in the hold where the trip needs it (kept there for leaving a far site: no leg moves,
    sells or jettisons FUEL), and, with `site.drift`, only the fuel to drift out where no CRUISE escape fits."""
    return TravelState(ship=ship, dest=site.waypoint, dock=False, allow_burn=s.burn, time_value=s.time_value,
                       drift_escape=site.drift)


def extractor_leg(s: ExtractionState, ship: str, site: SiteSpec, choice: SaleChoice,
                  divert: Diversion | None = None, kept: list[str] | None = None) -> CyclicalState:
    """Extract until one more yield could overflow the hold (jettisoning goods worth less than the choice's
    `keep_above`), then by `choice.sale` (sale.py): stand by (GIVE) until emptied (TRANSPORT), or sell it all at the
    site's markets (HERE) or on a sale route (BEST). The next cycle's extraction waits out the cooldown the last one
    started, so a sale at the site costs no extraction time. With a `divert` (a self-selling extractor), it delivers
    the diverted good to the contract before selling; `kept` goods are never jettisoned (diversion.py)."""
    extract = ExtractCargoState(ship=ship, at=site.waypoint, mode=site.mode, values=choice.values,
                                min_value=choice.keep_above, min_room=s.max_yield.get(ship) or None, burn=s.burn,
                                keep=["FUEL", *(kept or []), *kept_of(site)],
                                time_value=s.time_value, drift_escape=site.drift)
    then = {TRANSPORT: lambda: _stand(s, ship, site, SiteRole.GIVE),
            HERE: lambda: SellCargoState(ship=ship, markets=list(site.sell_at), jettison_unsold=True),
            BEST: lambda: SellCargoState(ship=ship, route=True, jettison_unsold=True, burn=s.burn,
                                         time_value=choice.time_value)}[choice.sale]()
    steps = [extract, *deliver_for(s, ship, divert if choice.sale != TRANSPORT else None), then]
    return _cycle(s, ship, init=_trip(s, ship, site), task=SequenceState(ship=ship, steps=steps))


def store_leg(s: ExtractionState, ship: str, site: SiteSpec) -> CyclicalState:
    """Park at the site in orbit and stand by (STORE) until released."""
    return _cycle(s, ship, init=_trip(s, ship, site), task=_stand(s, ship, site, SiteRole.STORE))


def surveyor_leg(s: ExtractionState, ship: str, site: SiteSpec) -> CyclicalState:
    """Survey the site until `site.surveys` valid surveys are cached."""
    survey = SurveyState(ship=ship, waypoint=site.waypoint, target_valid=site.surveys, min_validity=SURVEY_VALIDITY,
                         one_way=site.drift, goods=list(site.prefer_goods))
    return _cycle(s, ship, init=_trip(s, ship, site), task=survey)


def transport_leg(s: ExtractionState, ship: str, site: SiteSpec, divert: Diversion | None = None) -> CyclicalState:
    """Go to the site and stand by (TAKE) until the hold is full, then (with a `divert`: deliver the diverted good
    to the contract and) sell it all on the best sale route."""
    sell = SellCargoState(ship=ship, route=True, jettison_unsold=True, burn=s.burn, time_value=s.time_value)
    task = SequenceState(ship=ship, steps=[*deliver_for(s, ship, divert), sell]) if divert else sell
    leg = _cycle(s, ship, start=_stand(s, ship, site, SiteRole.TAKE), task=task)
    leg.prepare = Prepare.RESET  # no init or reset: the stand-by flies to the site itself
    return leg
