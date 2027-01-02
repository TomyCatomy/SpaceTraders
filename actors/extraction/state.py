"""ExtractionState: the sites, their ships, the shared transports, and what the site actor knows of them."""
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import model_validator

from actors.extract import MINE, SIPHON
from actors.extraction.diversion_model import Diversion, ExtractionDiversions
from actors.extraction.legacy import drop_stores
from actors.extraction.members import ExtractionMembers
from actors.extraction.rank import HAUL_TIME_VALUE
from actors.extraction.site import SiteSpec
from runtime.leases import ship_lease
from runtime.state import BaseState, ShipRequest

POLL = timedelta(minutes=2)  # the site actor looks again at least this often (stores fill, surveys expire)
MAX_FAILURES = 5  # failed cycles in a row before a ship is given up
# Keep a mined good only if it is worth at least this share of the site's best good (net per unit hauled): a unit
# of hold space carries one unit whatever it is, so low-value goods (ICE_WATER 13, QUARTZ_SAND 18 next to ores of
# 50+) crowd out what pays. 0.35 drops goods worth less than about a third of the best.
DEFAULT_MIN_VALUE_SHARE = 0.35


class ExtractionError(Exception):
    """Every ship of the extraction was given up. Permanent."""


class ExtractionPhase(StrEnum):
    SHIPS = "SHIPS"
    SAW_SHIPS = "SAW_SHIPS"
    RUN = "RUN"  # absorb finished legs, start due ones, pick a transfer; wait for legs, nudges or POLL
    TRANSFER = "TRANSFER"


class ExtractionState(ExtractionMembers, ExtractionDiversions, BaseState):
    kind: Literal["extraction"] = "extraction"
    phase: ExtractionPhase = ExtractionPhase.SHIPS

    sites: list[SiteSpec]
    transports: list[str] = []
    transports_wanted: int = 0  # borrow pool ships until this many transports (0: only `transports`)
    route_trade: bool = False  # its transports trade at the markets their trips visit (actors/along)
    burn: bool = True
    time_value: float = HAUL_TIME_VALUE  # credits/s: the transports' trips and the sale routes value time at this
    max_trips: int | None = None  # stop after this many sale trips (None: run until cancelled or stopped)
    stopping: bool = False  # no new cycles; stand-bys are released; DONE once every leg has ended
    min_value_share: float = DEFAULT_MIN_VALUE_SHARE  # a site without `min_value`: keep goods worth this x the best
    leaving: dict[str, str | None] = {}  # ship -> the site it moves to once its leg ends (None: it leaves the actor)
    released: list[str] = []  # the latest ships that left (removed by a control command)
    selling_off: list[str] = []  # leaving ships that still make one sale of their cargo (legacy.py)
    unread: list[str] = []  # ships added while running, read before their first leg
    diversions: list[Diversion] = []  # units carried to a contract instead of sold (diversion.py)

    system: str | None = None
    capacity: dict[str, int] = {}  # ship -> cargo capacity (from the fleet read)
    speed: dict[str, int] = {}
    cargo: dict[str, dict[str, int]] = {}  # a transport's hold between cycles, as last seen
    legs: dict[str, str] = {}  # ship -> its running leg's actor id
    heading: dict[str, str] = {}  # transport -> the site its running cycle serves
    max_yield: dict[str, int] = {}  # extractor -> its largest single yield of the last hour (else its guess is used)
    yields: dict[str, list[list[float]]] = {}  # extractor -> its [time, units] yields of the last hour
    guess: dict[str, int] = {}  # extractor -> its guessed yield per extraction (from its mounts), until one is seen
    carried: dict[str, dict[str, int]] = {}  # extractor -> its hold as its latest leg ended (kept goods stay aboard)
    rates: dict[str, list[list[float]]] = {}  # extractor -> its latest cycles' [kept units, extracting seconds]
    site_goods: dict[str, list[str]] = {}  # site -> the goods its extractors have yielded there
    location: dict[str, str] = {}  # transport -> its waypoint as last seen (between cycles)
    sale_point: dict[str, str] = {}  # site -> where its latest load was sold last
    sale_view: dict[str, Any] = {}  # self-selling site -> its latest leg's sale choice and values (sale.py)
    sizing: dict[str, Any] = {}  # transports needed per site and in all (sizing.py), as of the latest RUN step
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

    @model_validator(mode="before")
    @classmethod
    def _without_stores(cls, data: Any) -> Any:
        return drop_stores(data)

    @model_validator(mode="after")
    def _check(self) -> "ExtractionState":
        ships = self.all_ships()
        if len(set(ships)) != len(ships):
            raise ValueError(f"a ship has two roles: {ships}")
        if any(site.mode not in (MINE, SIPHON) for site in self.sites):
            raise ValueError("every site needs a mode: MINE or SIPHON")
        return self

    def all_ships(self) -> list[str]:
        return [ship for site in self.sites for ship in site.ships()] + list(self.transports)

    def site_of(self, waypoint: str) -> SiteSpec | None:
        return next((site for site in self.sites if site.waypoint == waypoint), None)

    def route_traders(self) -> list[str]:
        return list(self.transports)

    def extractors(self) -> list[str]:
        return [ship for site in self.sites for ship in site.extractors]

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.all_ships()}  # lent to the legs; this actor transfers between them

    def missing(self) -> int:
        return max(0, self.transports_wanted - len(self.transports))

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
