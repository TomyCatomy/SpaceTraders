"""BuyShips' state."""
from datetime import timedelta
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel

from actors.buy_ships.handover import Bought, _Handing
from actors.buy_ships.models import DELIVERY_TIME_VALUE, MAX_SOURCE_JUMPS, Target, YardCost
from actors.buy_ships.signatures import ship_signature
from actors.jump import JumpLink
from models.fleet.ship import Ship
from runtime.leases import ship_lease
from runtime.state import BaseState, Then

BUY_SHIPS_LEASE = "buy_ships"  # one order at a time, except `local` ones: one per system


def local_lease(system: str | None) -> str:
    return f"{BUY_SHIPS_LEASE}:{system}"


PRICE_MAX_AGE = timedelta(hours=13)  # cached ship prices younger than this count as known when choosing a shipyard
SOURCE_MAX_AGE = timedelta(days=1)  # the same across systems, where few yards are read often (ship prices move slowly)


def system_of(waypoint: str) -> str:
    """The system of a waypoint symbol (X1-AB12-C3 -> X1-AB12)."""
    return waypoint.rsplit("-", 1)[0]


class BuyShipsError(Exception):
    """The order cannot go on (e.g. no ship to stand at the shipyard). Permanent."""


class BuyPhase(StrEnum):
    SHIPS = "SHIPS"
    SAW_SHIPS = "SAW_SHIPS"
    SAW_HQ = "SAW_HQ"
    SHIPYARDS = "SHIPYARDS"
    SAW_SHIPYARDS = "SAW_SHIPYARDS"
    YARDS = "YARDS"
    SAW_YARDS = "SAW_YARDS"
    PICK = "PICK"
    ARRIVED = "ARRIVED"
    YARD = "YARD"
    SAW_YARD = "SAW_YARD"
    CREDITS = "CREDITS"
    SAW_CREDITS = "SAW_CREDITS"
    BUY = "BUY"
    HAND = "HAND"  # everything bought: wait until the dispatcher has handed every ship over (`then`)


class Spot(BaseModel):
    """One of our ships as last listed: where it is (or is going), how fast, and its spec signature."""
    system: str
    waypoint: str
    x: int
    y: int
    speed: int
    role: str
    signature: str
    docked: bool = False  # docked at `waypoint` when listed
    in_transit: bool = False  # flying to `waypoint` when listed (the API names the destination as its waypoint)
    fuel_capacity: int | None = None

    @classmethod
    def of(cls, ship: Ship) -> "Spot":
        dest = ship.nav.route.destination  # where it is, or where it is going while in transit
        return cls(system=ship.nav.systemSymbol, waypoint=ship.nav.waypointSymbol, x=dest.x, y=dest.y,
                   speed=ship.engine.speed, role=ship.registration.role, signature=ship_signature(ship),
                   docked=ship.nav.status == "DOCKED", in_transit=ship.nav.status == "IN_TRANSIT",
                   fuel_capacity=ship.fuel.capacity)

    def here(self) -> str | None:
        """Where the ship is now: None while it is still flying."""
        return None if self.in_transit else self.waypoint


class BuyShipsState(_Handing, BaseState):
    kind: Literal["buy_ships"] = "buy_ships"
    phase: BuyPhase = BuyPhase.SHIPS

    order: dict[str, int]  # ship type -> how many to buy (with fleet_target: how many the fleet should have)
    fleet_target: bool = False
    system: str | None = None  # None: the shipyard's system if given, else the presence ship's, else the HQ's
    # Counts only the ships new in `system` (given) as its own, so orders in other systems may run beside it.
    local: bool = False
    shipyard: str | None = None  # buy every type here only; None: choose a shipyard per type
    ship: str | None = None  # the presence ship; None: pick an unleased ship of the system
    dock: bool = True  # dock the presence ship at the shipyard
    allow_jump: bool = False  # the presence ship may jump to a shipyard in another system (TravelTo allow_jump)
    max_total_price: int | None = None  # spend at most this much on ships (this run)
    max_unit_price: int | None = None  # pay at most this for one ship
    price_max_age: timedelta = PRICE_MAX_AGE
    # What each ship bought is for (handover.py): one entry for all, or one per ship in purchase order; None: nothing
    # (the dispatcher may give it a job like any new ship).
    then: Then | list[Then] | None = None
    # Cheapest source (sources.py; neither `shipyard` nor `system` given): the yard per type across every known system.
    delivery: bool = False  # rank yards by price plus the presence ship's and the bought ship's trips
    deliver_to: str | None = None  # where the ships are first needed; None: from `then`
    time_value: float = DELIVERY_TIME_VALUE  # credits per second of a ship's time on those trips
    source_max_age: timedelta | None = SOURCE_MAX_AGE  # cached prices older than this are not used to choose
    max_jumps: int = MAX_SOURCE_JUMPS
    anywhere: bool | None = None  # decided at the first listing: no `shipyard` and no `system` were given
    sources: dict[str, list[YardCost]] = {}  # type -> the best yards as ranked (at most 3), the first chosen
    links: list[JumpLink] = []  # the cache's built jump links, for the trips' gate paths
    targets: list[Target | None] | None = None  # where each `then` entry's ship goes first (deliver.py)

    # The fleet, as last listed (plus ships returned by purchases). `before`: the ships that existed at the start.
    before: list[str] | None = None
    fleet: dict[str, Spot] = {}
    known_types: dict[str, str] = {}  # ship symbol -> type, from purchase responses
    signatures: dict[str, str] = {}  # ship type -> spec signature, from shipyard reads with specs

    # The system's shipyards.
    shipyards: list[str] | None = None
    coords: dict[str, tuple[int, int]] = {}
    yard_cursor: int = 0
    yards_read: bool = False
    sells: dict[str, list[str]] = {}  # shipyard -> types it sells
    prices_seen: dict[str, dict[str, int]] = {}  # shipyard -> type -> price, recent enough to trust
    yards: dict[str, str] = {}  # type -> shipyard we buy it at; fixed once chosen

    # The presence ship's waypoint, and this visit's reads (cleared on every move and re-listing).
    location: str | None = None
    target_type: str | None = None  # the type `price` is for
    price: int | None = None
    credits: int | None = None
    budgeted: bool = False  # `credits` were answered by the budget (budget.py); `budget_note`: why it refuses
    budget_note: str | None = None
    claim: str | None = None  # the budget claim last asked for
    quotes: dict[str, int] = {}  # type -> last price seen (for a purchase whose response was lost)

    # Bookkeeping.
    bought: list[Bought] = []
    spent: int = 0
    skipped: dict[str, str] = {}  # type -> why no (more) ships of it are bought

    def claims(self) -> set[str]:
        claims = {local_lease(self.system) if self.local else BUY_SHIPS_LEASE} | self.handover_claims()
        if self.ship is not None:
            claims.add(ship_lease(self.ship))
        return claims
