"""ExtractionState: the sites, their ships, the shared transports, and what the site actor knows of them."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, model_validator

from actors.extract import MINE, SIPHON
from actors.extraction.rank import HAUL_TIME_VALUE
from runtime.leases import ship_lease
from runtime.state import BaseState, ShipRequest

DEFAULT_SURVEYS = 3  # valid surveys a site's surveyor keeps in stock
POLL = timedelta(minutes=2)  # the site actor looks again at least this often (stores fill, surveys expire)
MAX_FAILURES = 5  # failed cycles in a row before a ship is given up
SURVEY_VALIDITY = timedelta(minutes=10)  # a survey counts as in stock while valid this much longer


class ExtractionError(Exception):
    """Every ship of the extraction was given up. Permanent."""


class SiteSpec(BaseModel):
    waypoint: str
    mode: str = MINE  # MINE (an asteroid) or SIPHON (a gas giant)
    extractors: list[str]
    store: str | None = None  # the ship parked there that buffers the yield (None: borrowed, or none lent yet)
    surveyor: str | None = None  # keeps `surveys` valid surveys of the site in stock (MINE only)
    surveys: int = DEFAULT_SURVEYS
    drift: bool = False  # far site: its ships' trips there keep only the fuel to DRIFT out where no CRUISE escape fits

    def ships(self) -> list[str]:
        return [*self.extractors, *([self.store] if self.store else []), *([self.surveyor] if self.surveyor else [])]


class ExtractionPhase(StrEnum):
    SHIPS = "SHIPS"
    SAW_SHIPS = "SAW_SHIPS"
    RUN = "RUN"  # absorb finished legs, start due ones, pick a transfer; wait for legs, nudges or POLL
    TRANSFER = "TRANSFER"


class ExtractionState(BaseState):
    kind: Literal["extraction"] = "extraction"
    phase: ExtractionPhase = ExtractionPhase.SHIPS

    sites: list[SiteSpec]
    transports: list[str] = []
    transports_wanted: int = 0  # borrow pool ships until this many transports (0: only `transports`)
    burn: bool = True
    time_value: float = HAUL_TIME_VALUE  # credits/s: the transports' trips and the sale routes value time at this
    max_trips: int | None = None  # stop after this many sale trips (None: run until cancelled or stopped)
    stopping: bool = False  # no new cycles; stand-bys are released; DONE once every leg has ended

    system: str | None = None
    capacity: dict[str, int] = {}  # ship -> cargo capacity (from the fleet read)
    speed: dict[str, int] = {}
    cargo: dict[str, dict[str, int]] = {}  # a transport's hold between cycles, as last seen
    legs: dict[str, str] = {}  # ship -> its running leg's actor id
    heading: dict[str, str] = {}  # transport -> the site its running cycle serves
    max_yield: dict[str, int] = {}  # extractor -> largest yield seen
    cycles: dict[str, int] = {}  # ship -> cycles finished
    ship_failures: dict[str, int] = {}  # ship -> failed cycles in a row
    retry_at: dict[str, datetime] = {}
    transfer: dict[str, Any] | None = None
    offered: list[str] = []  # lent, not leased yet
    borrowed: list[str] = []  # lent ships in use; their lender takes them back when this actor ends

    transfers: int = 0
    trip_count: int = 0
    sold: dict[str, int] = {}
    earned: int = 0
    trips: list[dict[str, Any]] = []  # the latest sale trips: ship, site, sold, earned, planned value
    problems: list[str] = []  # the latest failures

    @model_validator(mode="after")
    def _check(self) -> "ExtractionState":
        ships = self.all_ships()
        if len(set(ships)) != len(ships):
            raise ValueError(f"a ship has two roles: {ships}")
        if any(site.mode not in (MINE, SIPHON) or not site.extractors for site in self.sites):
            raise ValueError("every site needs a mode (MINE or SIPHON) and at least one extractor")
        return self

    def all_ships(self) -> list[str]:
        return [ship for site in self.sites for ship in site.ships()] + list(self.transports)

    def extractors(self) -> list[str]:
        return [ship for site in self.sites for ship in site.extractors]

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.all_ships()}  # lent to the legs; this actor transfers between them

    def missing(self) -> int:
        stores = sum(site.store is None for site in self.sites)
        return stores + max(0, self.transports_wanted - len(self.transports))

    def ship_request(self) -> ShipRequest | None:
        count = self.missing() - len(self.offered)
        if self.finished or self.phase is not ExtractionPhase.RUN or count <= 0:
            return None
        return ShipRequest(count=count, system=self.system)

    def offer_ships(self, ships: list[str]) -> list[str]:
        request = self.ship_request()
        if request is None:
            return []
        taken = [s for s in ships if s not in self.all_ships() and s not in self.offered][:request.count]
        self.offered = [*self.offered, *taken]
        return taken


def stop_extraction(state: BaseState) -> None:
    """A `Supervisor.update` change: wind the extraction down (no new cycles, waiting ships released)."""
    if isinstance(state, ExtractionState) and not state.finished:
        state.stopping = True
        state.busy_until = None
        state.awaiting_nudge = False
