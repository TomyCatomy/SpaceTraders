"""
How many transports each site needs to keep up with its extractors (`transports_needed`), for the operator.

A site yields `rate` kept units per second (rates.py: its active extractors' measured rates). One transport of hold
`hold` and speed `speed` carries `hold` units per cycle: the trip from the site to where the site's latest load was
sold (until one is sold: the nearest market), the trip back and SELL_SECONDS of selling. So the site needs
`rate x cycle / hold` transports; the total is the sum over the sites (a transport serves any site). Shown for the
reference transport (the actor's transport with the largest hold, else a 40-unit shuttle at speed 15) and for each
hold in REFERENCE_HOLDS at the same speed. A site whose extractors sell their own cargo (`sale` here, best or
auto) needs none.

Buying (done by the operator, not here): the owner's rule is to buy the largest cargo ships available (light
haulers, 80 units) while the shortfall is at least one of them (`needed_by_hold["80"]` minus what the fleet
carries), and smaller ones (40-unit shuttles) only to match the last fraction of the supply. More holds than needed
only wait longer at the sites (a transport leaves once a site will fill it on arrival: departure.py).
"""
import math
from typing import Any

from actors.extraction.departure import active_extractors
from actors.extraction.rates import site_rate
from actors.extraction.sale import hauls
from actors.extraction.site import SiteSpec
from actors.extraction.state import ExtractionState
from actors.extraction.trips import coords_of, trip_seconds
from actors.extraction.worth import rates
from actors.routing import distance
from runtime.actor import StepContext

SELL_SECONDS = 120  # per trip: docking, reading the market, a few sale transactions, refuelling (several requests)
REFERENCE_HOLDS = (40, 80)  # a shuttle, a light hauler
DEFAULT_SPEED, DEFAULT_HOLD = 15, 40


def transport_sizing(s: ExtractionState, ctx: StepContext) -> dict[str, Any]:
    coords, (speed, hold) = coords_of(s, ctx), _reference(s)
    markets = _markets(s, ctx)
    sites = {site.waypoint: site_need(s, coords, markets, site, speed, hold) for site in s.sites}
    needed = sum(n["needed"] for n in sites.values())
    by_hold = {h: round(sum(n["needed_by_hold"][h] for n in sites.values()), 2) for h in map(str, REFERENCE_HOLDS)}
    return {"transports": len(s.transports), "speed": speed, "hold": hold, "needed": round(needed, 2),
            "needed_ships": math.ceil(needed - 1e-9), "needed_by_hold": by_hold, "sites": sites}


def site_need(s: ExtractionState, coords: dict, markets: list[str], site: SiteSpec, speed: int,
              hold: int) -> dict[str, Any]:
    rate = site_rate(s.rates, site, active_extractors(s, site))
    if not hauls(s, site):  # its extractors sell themselves: no transport
        return {**rates(s, site, rate), "sale_point": next(iter(site.sell_at), None),
                "sale": site.sale, "cycle_seconds": 0, "hold": hold, "needed": 0.0,
                "needed_by_hold": {str(h): 0.0 for h in REFERENCE_HOLDS}}
    sale = s.sale_point.get(site.waypoint) or _nearest(coords, markets, site.waypoint)
    cycle = 2 * trip_seconds(s, coords, speed, site.waypoint, sale) + SELL_SECONDS
    return {**rates(s, site, rate), "sale_point": sale, "sale": site.sale, "cycle_seconds": cycle,
            "hold": hold, "needed": round(rate * cycle / max(1, hold), 2),
            "needed_by_hold": {str(h): round(rate * cycle / h, 2) for h in REFERENCE_HOLDS}}


def _reference(s: ExtractionState) -> tuple[int, int]:
    known = [t for t in s.transports if s.capacity.get(t)]
    if not known:
        return DEFAULT_SPEED, DEFAULT_HOLD
    best = max(known, key=lambda t: (s.capacity[t], t))
    return s.speed.get(best, DEFAULT_SPEED), s.capacity[best]


def _markets(s: ExtractionState, ctx: StepContext) -> list[str]:
    reader = getattr(ctx.cache, "reader", None)
    if reader is None or not hasattr(reader, "waypoints_with_trait") or s.system is None:
        return []
    return [w.symbol for w in reader.waypoints_with_trait(s.system, "MARKETPLACE")]


def _nearest(coords: dict, markets: list[str], site: str) -> str | None:
    known = [m for m in markets if m in coords]
    if site not in coords or not known:
        return None
    return min(known, key=lambda m: (distance(coords[m], coords[site]), m))
