"""Winding a site down: once its last extractor is gone, its surveyor retires and the site disappears."""
from collections.abc import Iterable

from actors.extraction.changes import retire
from actors.extraction.site import SiteSpec
from actors.extraction.state import ExtractionState


def _incoming(s: ExtractionState) -> set[str]:
    return {target for target in s.leaving.values() if target is not None}


def stranded(s: ExtractionState, removing: Iterable[str]) -> list[str]:
    """The surveyors that lose their site if `removing` ships go (every extractor of it): the ones a removal that
    holds ships should hold too."""
    gone, incoming = set(removing) | set(s.leaving), _incoming(s)
    return [site.surveyor for site in s.sites if site.waypoint not in incoming and site.extractors
            and set(site.extractors) <= gone and site.surveyor]


def close_empty_sites(s: ExtractionState) -> list[str]:
    """A site with no extractor and none on the way (the RUN step): its surveyor leaves (it goes back to the
    dispatcher), and the site is dropped once it and the transports heading there are gone. With no site left the
    extraction stops (DONE once every leg has ended). Returns the sites dropped."""
    incoming = _incoming(s)
    empty = [site for site in s.sites if not site.extractors and site.waypoint not in incoming]
    for site in empty:
        _wind_down(s, site)
    closed = [site.waypoint for site in empty if not site.ships() and site.waypoint not in s.heading.values()]
    s.sites = [site for site in s.sites if site.waypoint not in closed]
    if closed and not s.sites:
        s.stopping = True
    return closed


def _wind_down(s: ExtractionState, site: SiteSpec) -> None:
    if site.surveyor is not None:
        retire(s, site, site.surveyor)
