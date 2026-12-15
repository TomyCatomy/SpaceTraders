"""The drones an extraction site needs: where to buy one, and the yield rates our own extractions measured."""
from typing import Any, Iterable

from actors.extract import MINE, SIPHON
from actors.extraction import ExtractionState, rate_of
from actors.jump import system_of
from actors.prospect.opportunities.models import DroneOffer
from actors.routing import distance

DRONE_TYPES = {MINE: "SHIP_MINING_DRONE", SIPHON: "SHIP_SIPHON_DRONE"}  # the extractor bought per mode


def drone_offer(reader: Any, mode: str, site: str, coords: dict[str, tuple[int, int]]) -> DroneOffer | None:
    """The nearest priced yard of the site's system selling the mode's drone, else the cheapest priced one
    elsewhere, else a yard that only lists it (no price known)."""
    ship_type, system = DRONE_TYPES[mode], system_of(site)
    priced = reader.ship_prices(ship_type)
    here = [p for p in priced if p.system == system and p.shipyard in coords and site in coords]
    if here:
        best = min(here, key=lambda p: (distance(coords[site], coords[p.shipyard]), p.purchase_price))
        return _offer(best, round(distance(coords[site], coords[best.shipyard]), 1))
    if priced:
        return _offer(priced[0], None)  # cheapest first
    listed = reader.shipyards_selling(ship_type)
    return None if not listed else DroneOffer(ship_type=ship_type, shipyard=listed[0], system=system_of(listed[0]),
                                              price=None, distance=None, prices_at=None)


def _offer(price: Any, d: float | None) -> DroneOffer:
    return DroneOffer(ship_type=price.ship_type, shipyard=price.shipyard, system=price.system,
                      price=price.purchase_price, distance=d, prices_at=price.prices_at)


def measured_rates(states: Iterable[Any]) -> dict[str, float]:
    """site -> kept units per second per extractor, the mean over the extractors there that have measured cycles,
    from our extraction actors' states (dicts or ExtractionStates)."""
    found: dict[str, list[float]] = {}
    for state in states:
        s = state if isinstance(state, ExtractionState) else ExtractionState.model_validate(state)
        for site in s.sites:
            found.setdefault(site.waypoint, []).extend(rate_of(s.rates, e) for e in site.extractors if s.rates.get(e))
    return {site: sum(rates) / len(rates) for site, rates in found.items() if rates}
