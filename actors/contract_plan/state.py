"""PlanContract's state."""
import functools
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import model_validator

from actors.contract import ContractError, remember_infeasible
from actors.contract_plan.members import ContractMembers
from models.contracts.contract import ContractOrder
from runtime.actor import Outcome, StepContext
from runtime.leases import contract_lease, ship_lease
from runtime.state import BaseState, ShipRequest

PRICE_MAX_AGE = timedelta(hours=1)  # cached prices younger than this count as known when choosing a seller

# The value of a contract ship's time, credits per second, for its trips' routes (TravelState.time_value): 20/s is
# 72,000/h, about what a contract hauler earned live. A constant, not derived from the contract (its reward over an
# estimated duration): that estimate is not available when the trips are built. BURN pays above fuel price / 100 *
# speed / 12.5 credits/s (about 3/s at speed 36 and 100 per FUEL unit), so at 20/s the routes are nearly the fastest;
# the value keeps BURN off only where it saves too little time for its fuel.
CONTRACT_TIME_VALUE = 20.0


DEFAULT_BORROW = 3  # the `contract` job borrows at most this many pool ships (a pool keeps one running copy)


class PlanPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_CONTRACT = "SAW_CONTRACT"
    SAW_CONTRACTS = "SAW_CONTRACTS"
    NEGOTIATE_DOCK = "NEGOTIATE_DOCK"
    NEGOTIATE = "NEGOTIATE"
    WAYPOINTS = "WAYPOINTS"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"
    MARKETS = "MARKETS"
    SAW_MARKETS = "SAW_MARKETS"
    BORROW = "BORROW"  # waiting (at most BORROW_WAIT) for the ships it asked to borrow
    ACCEPT = "ACCEPT"
    HAULED = "HAULED"


MUTATING = frozenset({PlanPhase.NEGOTIATE_DOCK, PlanPhase.NEGOTIATE, PlanPhase.ACCEPT})


class ContractPlanState(ContractMembers, BaseState):
    kind: Literal["contract_plan"] = "contract_plan"
    phase: PlanPhase = PlanPhase.SHIP

    ship: str  # the hauler
    contract_id: str | None = None  # None: use the first usable contract, or negotiate one
    negotiate: bool = True  # with no usable contract, negotiate one (else fail)
    max_unit_price: int | None = None  # buyers stop buying above this purchase price (fail if they bought none)
    # Without it buyers never stop on price: the payment-based limit (limits.py) only paces them.
    price_max_age: timedelta = PRICE_MAX_AGE  # cached prices this young decide the seller
    buyers: list[str] = []  # more ships that buy at the sellers (the ship itself always does)
    miners: list[str] = []  # ships with mining lasers, for goods no market sells
    haulers: list[str] = []  # ships that carry what the miners extract (none: the miners deliver themselves)
    prefer_mining: bool = False  # mine a good (when an asteroid is known for it) even if a market sells it
    burn: bool = True  # every trip of the contract's ships may fly BURN hops (the one switch; see build_suppliers)
    time_value: float | None = CONTRACT_TIME_VALUE  # those trips' value of time, credits/s; None: the fastest route
    borrow: int = 0  # at most this many more ships to borrow as buyers when the goods need more than one hold

    # Borrowing (loans.py): asked once, before the suppliers are built; borrowed ships join `buyers`.
    cargo_capacity: int = 0  # the hauler's hold, as last seen
    borrow_asked: bool = False
    borrow_wanted: int = 0  # ships asked for, while in BORROW
    borrow_until: datetime | None = None  # when the plan stops waiting for lent ships
    offered: list[str] = []  # lent, taken (leased) in the BORROW step
    borrowed: list[str] = []  # the buyers that were lent; the lender takes them back when the plan ends

    # The hauler, as last seen.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None

    # The contract, as last seen.
    accepted: bool = False
    fulfilled: bool = False
    deliveries: list[ContractOrder] = []
    on_accepted: int = 0
    on_fulfilled: int = 0  # 0 (a plan stored before it was kept): its buyers get no price limit (limits.py)
    # The profit check (margin.py): credits it should leave at the known prices (None: unknown), and whether it was
    # accepted expecting a loss (the game cannot replace an offer at once, and the pipeline is worth more).
    expected_margin: int | None = None
    accepted_at_loss: bool = False

    # The system: coordinates, markets (good -> EXPORT / EXCHANGE), asteroids (their traits), known prices.
    coords: dict[str, tuple[int, int]] | None = None
    marketplaces: list[str] = []
    market_cursor: int = 0
    markets_read: bool = False
    sells: dict[str, dict[str, str]] = {}
    asteroids: dict[str, list[str]] = {}
    prices_seen: dict[str, dict[str, int]] = {}  # market -> good -> purchase price, recent enough to trust
    sellers: dict[str, str] = {}  # good -> market it is bought at; fixed once chosen
    mines: dict[str, str] = {}  # good -> asteroid it is mined at; fixed once chosen

    # Bookkeeping, from this plan and its haul.
    negotiated: bool = False
    earned: int = 0
    acquired: int = 0
    delivered: int = 0

    @model_validator(mode="after")
    def _check_ships(self) -> "ContractPlanState":
        ships = [self.ship, *self.buyers]
        if len(set(ships)) != len(ships):
            raise ValueError(f"the ship and the buyers must be different ships: {ships}")
        crew = [*self.buyers, *self.miners, *self.haulers]  # the ship itself may also mine or haul
        if len(set(crew)) != len(crew):
            raise ValueError(f"buyers, miners and haulers must be different ships: {crew}")
        return self

    def all_ships(self) -> list[str]:
        return list(dict.fromkeys([self.ship, *self.buyers, *self.miners, *self.haulers]))

    def ship_request(self) -> ShipRequest | None:
        missing = self.borrow_wanted - len(self.offered) - len(self.borrowed)
        if self.phase != PlanPhase.BORROW or self.finished or missing <= 0:
            return None
        return ShipRequest(count=missing, system=self.system)

    def offer_ships(self, ships: list[str]) -> list[str]:
        request = self.ship_request()
        if request is None:
            return []
        taken = [s for s in ships if s not in self.all_ships() and s not in self.offered][:request.count]
        self.offered = [*self.offered, *taken]
        return taken

    def claims(self) -> set[str]:
        claims = {ship_lease(ship) for ship in self.all_ships()}
        if self.contract_id is not None:
            claims.add(contract_lease(self.contract_id))
        return claims


def _remembers_infeasible(step):
    """Step decorator: remember a ContractError for the job factory, then let it fail the step as usual."""
    @functools.wraps(step)
    async def wrapper(s: ContractPlanState, ctx: StepContext) -> Outcome:
        try:
            return await step(s, ctx)
        except ContractError as error:
            remember_infeasible(s.contract_id, ctx, str(error))
            raise
    return wrapper
