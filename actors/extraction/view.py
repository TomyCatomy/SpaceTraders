"""The operator's view of an Extraction: its sites and ships by role, measured rates, and transports needed."""
from typing import Any

from actors.extraction.rates import rate_of
from actors.extraction.sale import view as sale_view
from actors.extraction.state import ExtractionState
from actors.extraction.worth import rates


def extraction_view(s: ExtractionState) -> dict[str, Any]:
    return {"actor_id": s.actor_id, "status": s.status.value, "phase": str(s.phase), "stopping": s.stopping,
            "sites": [_site(s, site) for site in s.sites], "transports": [_ship(s, t) for t in s.transports],
            "leaving": dict(s.leaving), "released": list(s.released), "borrowed": list(s.borrowed),
            "transports_needed": s.sizing, "trip_count": s.trip_count, "earned": s.earned, "sold": dict(s.sold),
            "transfers": s.transfers, "diversions": [d.model_dump(mode="json") for d in s.diversions],
            "problems": list(s.problems), "last_error": s.last_error}


def _site(s: ExtractionState, site) -> dict[str, Any]:
    return {"waypoint": site.waypoint, "mode": site.mode, "store": site.store, "want_store": site.want_store,
            "surveyor": site.surveyor, "retiring": list(site.retiring), "min_value": site.min_value,
            "drift": site.drift, "keep": list(site.keep), "prefer_goods": list(site.prefer_goods),
            "held": dict(s.held.get(site.waypoint, {})), "sell_at": list(site.sell_at), **sale_view(s, site),
            "extractors": [_ship(s, e) | _rate(s, e) for e in site.extractors],
            **rates(s, site, sum(rate_of(s.rates, e) for e in site.extractors if e not in s.leaving))}


def _ship(s: ExtractionState, ship: str) -> dict[str, Any]:
    return {"ship": ship, "leg_actor_id": s.legs.get(ship), "heading": s.heading.get(ship),
            "leaving": ship in s.leaving, "moving_to": s.leaving.get(ship), "cycles": s.cycles.get(ship, 0),
            "failures": s.ship_failures.get(ship, 0), "capacity": s.capacity.get(ship)}


def _rate(s: ExtractionState, ship: str) -> dict[str, Any]:
    samples = s.rates.get(ship) or []
    return {"units_per_hour": round(rate_of(s.rates, ship) * 3600, 1), "measured_cycles": len(samples),
            "default_rate": not samples, "max_yield": s.max_yield.get(ship)}

