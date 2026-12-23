"""What the checks read of the game, fetched from HQ once before they run."""
from dataclasses import dataclass, field
from datetime import datetime
from types import SimpleNamespace
from typing import Any

from scripts.startup.api import HqClient
from scripts.startup.observe import Observation


@dataclass
class CheckReads:
    """The reads `check` makes, answered from what was fetched."""
    site: Any = None  # the home gate's construction
    prices: list = field(default_factory=list)  # the system's known goods prices
    ships: dict = field(default_factory=dict)  # the extraction ships, in full
    valid: list = field(default_factory=list)  # the system's valid surveys
    flights: dict = field(default_factory=dict)  # (ship, site) -> seconds

    def construction(self, _gate: str) -> Any:
        if self.site is None:
            return None
        materials = [SimpleNamespace(tradeSymbol=m.good, fulfilled=m.fulfilled) for m in self.site.materials]
        return SimpleNamespace(value=SimpleNamespace(isComplete=self.site.is_complete, materials=materials))

    def cheapest(self, good: str, system: str | None = None) -> list:
        return sorted((p for p in self.prices if p.good == good), key=lambda p: (p.purchase_price, p.market))

    def ship(self, symbol: str) -> Any:
        return None if symbol not in self.ships else SimpleNamespace(value=self.ships[symbol])

    def surveys(self, waypoint: str, valid_at: datetime | None = None) -> list:
        return [s for s in self.valid if s.waypoint == waypoint]

    def flight(self, ship: str, site: str) -> float | None:
        """From where the ship is (or is flying to) to `site` with the fuel it has."""
        return self.flights.get((ship, site))


async def check_reads(hq: HqClient, obs: Observation) -> CheckReads:
    reads = CheckReads()
    if obs.system is None:
        return reads
    if obs.gate:
        reads.site = await hq.construction(obs.gate)
    reads.prices = await hq.prices(obs.system)
    await _extraction(hq, obs, reads)
    return reads


async def _extraction(hq: HqClient, obs: Observation, reads: CheckReads) -> None:
    sites = [s for run in obs.of_kind("extraction") if not run.paused and not run.stopping for s in run.sites]
    ships = sorted({ship for s in sites for ship in [*s.extractors, s.surveyor] if ship})
    if not ships:
        return
    reads.ships = {s.symbol: s for s in await hq.ship_details(ships)}
    reads.valid = await hq.surveys(obs.system)
    for drift in {s.drift for s in sites}:
        group = [s for s in sites if s.drift == drift]
        flying = sorted({ship for s in group for ship in [*s.extractors, s.surveyor] if ship})
        waypoints = sorted({s.waypoint for s in group})
        for found in await hq.flight_times(obs.system, flying, waypoints, drift=drift):
            reads.flights[found.ship, found.site] = found.seconds
