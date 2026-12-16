"""What a site's units are worth to its sale, for the views' `credits_per_hour` next to `units_per_hour`."""
from typing import Any

from actors.extraction.sale import HERE, using
from actors.extraction.site import SiteSpec
from actors.extraction.state import ExtractionState


def unit_value(s: ExtractionState, site: SiteSpec) -> float | None:
    """The mean value per unit of the goods the site yields at its sale (the prices its latest leg compared, the
    way it sells: `here` or `transport`, net of the haul); None while none is known."""
    prices = s.sale_view.get(site.waypoint, {}).get("prices") or {}
    way = "here" if using(s, site) == HERE else "transport"
    known = [p[way] for p in prices.values() if p.get(way)]
    return sum(known) / len(known) if known else None


def per_hour(units_per_hour: float, value: float | None) -> float | None:
    return None if value is None else round(units_per_hour * value, 1)


def rates(s: ExtractionState, site: SiteSpec, seconds_rate: float) -> dict[str, Any]:
    """`units_per_hour` for a rate in units per second, and `credits_per_hour` where a value per unit is known."""
    units = round(seconds_rate * 3600, 1)
    return {"units_per_hour": units, "credits_per_hour": per_hour(units, unit_value(s, site))}
