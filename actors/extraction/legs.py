"""The legs: one cyclical actor per ship and cycle, built for its role at a site."""
from uuid import uuid4

from actors.cyclical import CyclicalState, Prepare
from actors.extract import ExtractCargoState
from actors.extraction.site import SURVEY_VALIDITY, SiteSpec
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


def extractor_leg(s: ExtractionState, ship: str, site: SiteSpec, values: dict[str, float],
                  min_value: float = 0.0) -> CyclicalState:
    """Extract until one more yield could overflow the hold (jettisoning goods worth less than `min_value`), then
    stand by (GIVE) until emptied."""
    extract = ExtractCargoState(ship=ship, at=site.waypoint, mode=site.mode, values=values, min_value=min_value,
                                min_room=s.max_yield.get(ship) or None, burn=s.burn, time_value=s.time_value,
                                drift_escape=site.drift)
    task = SequenceState(ship=ship, steps=[extract, _stand(s, ship, site, SiteRole.GIVE)])
    return _cycle(s, ship, init=_trip(s, ship, site), task=task)


def store_leg(s: ExtractionState, ship: str, site: SiteSpec) -> CyclicalState:
    """Park at the site in orbit and stand by (STORE) until released."""
    return _cycle(s, ship, init=_trip(s, ship, site), task=_stand(s, ship, site, SiteRole.STORE))


def surveyor_leg(s: ExtractionState, ship: str, site: SiteSpec) -> CyclicalState:
    """Survey the site until `site.surveys` valid surveys are cached."""
    survey = SurveyState(ship=ship, waypoint=site.waypoint, target_valid=site.surveys, min_validity=SURVEY_VALIDITY,
                         one_way=site.drift)
    return _cycle(s, ship, init=_trip(s, ship, site), task=survey)


def transport_leg(s: ExtractionState, ship: str, site: SiteSpec) -> CyclicalState:
    """Go to the site and stand by (TAKE) until the hold is full, then sell it all on the best sale route."""
    sell = SellCargoState(ship=ship, route=True, jettison_unsold=True, burn=s.burn, time_value=s.time_value)
    leg = _cycle(s, ship, start=_stand(s, ship, site, SiteRole.TAKE), task=sell)
    leg.prepare = Prepare.RESET  # no init or reset: the stand-by flies to the site itself
    return leg
