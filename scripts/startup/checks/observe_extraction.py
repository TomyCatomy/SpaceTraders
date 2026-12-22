"""The extraction's reads: what each miner, siphon and surveyor has produced, and how far its site is."""
from typing import Any

from actors.extract import MINE
from actors.extraction import craft_of, flight_seconds, fuel_stations
from actors.trade import cached_coords
from scripts.startup.checks.facts import ExtractorFact
from scripts.startup.observe import Observation


def observe_extractors(obs: Observation, reader: Any) -> dict[str, ExtractorFact]:
    out: dict[str, ExtractorFact] = {}
    runs = [s for s in obs.of_kind("extraction") if not s.paused and not s.stopping]
    if not runs or obs.system is None:
        return out
    coords, stations = cached_coords(reader, obs.system), fuel_stations(reader, obs.system)
    for state in runs:
        for site in state.sites:
            for ship in site.extractors:
                role = "miner" if site.mode == MINE else "siphon"
                out[ship] = ExtractorFact(role, site.waypoint, _marks(state, reader, ship),
                                          flight=_flight(reader, coords, stations, ship, site),
                                          why=_why(state, reader, ship))
            if site.surveyor:
                views = reader.surveys(waypoint=site.waypoint, valid_at=obs.now)
                out[site.surveyor] = ExtractorFact(
                    "surveyor", site.waypoint, [v.signature for v in views], idle_ok=bool(views),
                    flight=_flight(reader, coords, stations, site.surveyor, site),
                    why=_why(state, reader, site.surveyor))
    return out


def _marks(state: Any, reader: Any, ship: str) -> list[str]:
    """Finished cycles, the latest absorbed yield, the hold and the cooldown as cached. Every extraction, siphon or
    survey starts a new cooldown, so a ship that passes its cargo on at once still shows it is working."""
    marks = [f"cycles:{state.cycles.get(ship, 0)}"]
    marks += [f"yield:{t}" for t, _ in state.yields.get(ship, [])[-1:]]
    cached = reader.ship(ship)
    if cached is None:
        return marks
    ends = cached.value.cooldown.expiration
    marks += [] if ends is None else [f"cooldown:{ends.isoformat()}"]
    return marks + [f"cargo:{i.symbol}:{i.units}" for i in cached.value.cargo.inventory]


def _why(state: Any, reader: Any, ship: str) -> str:
    cached = reader.ship(ship)
    hold = None if cached is None else cached.value.cargo
    if hold is not None and hold.capacity and hold.units >= hold.capacity:
        return f"its hold is full ({hold.units}/{hold.capacity}): the store or transports are not taking it"
    if state.ship_failures.get(ship):
        return f"{state.ship_failures[ship]} failed cycles: {state.problems[-1] if state.problems else 'unknown'}"
    if ship not in state.legs:
        return "no leg runs for it: the extraction has given it nothing to do"
    return "its leg runs: check where it is (fuel, a long trip) and whether the site yields goods worth keeping"


def _flight(reader: Any, coords: dict, stations: list[str], ship: str, site: Any) -> float | None:
    """Its whole flight to the site as known now: the leg it is flying, plus the rest as TravelTo would plan it from
    where that leg ends (a long trip is several legs, and timing the last alone calls the ship idle)."""
    cached = reader.ship(ship)
    if cached is None:
        return None
    nav, route = cached.value.nav, cached.value.nav.route
    leg = (route.arrival - route.departureTime).total_seconds() if nav.status == "IN_TRANSIT" else 0.0
    if leg and route.destination.symbol == site.waypoint:
        return leg
    rest = flight_seconds(coords, stations, route.destination.symbol, site.waypoint,
                          craft_of(cached.value, site.drift), cached.value.fuel.current)
    return None if rest is None else leg + rest
