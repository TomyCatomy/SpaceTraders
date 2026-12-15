"""DeliverContract's state: what it reads off the ship and contract, and which phase comes next."""
from enum import StrEnum
from typing import Literal

from actors.jump import system_of
from actors.supply import DropOffState
from actors.travel import TravelState
from models.contracts.contract import Contract, ContractOrder
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Call, Outcome


class DeliverError(Exception):
    """The contract cannot take these deliveries. Permanent: retrying cannot help."""


class DeliverPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_CONTRACT = "SAW_CONTRACT"
    ARRIVED = "ARRIVED"
    HOME = "HOME"  # the trip back to `home` (another system) is done
    DELIVER = "DELIVER"


class DeliverContractState(DropOffState):
    kind: Literal["contract_deliver"] = "contract_deliver"
    phase: DeliverPhase = DeliverPhase.SHIP

    contract_id: str  # an accepted PROCUREMENT contract
    # A contract in another system: fly there through the gates (TravelTo `allow_jump`, `via`: the gates to jump to in
    # turn), and after the last delivery back to where the ship started (`home`, from the first read), through `back`.
    allow_jump: bool = False
    via: list[str] = []
    back: list[str] = []
    home: str | None = None

    # The ship, as last seen. While in transit, `location` is where it is going.
    location: str | None = None
    nav_status: str | None = None

    # The contract's terms for the good, as last seen.
    terms: list[ContractOrder] = []
    target: int | None = None  # with `max_units`: the good's total unitsFulfilled to stop at; fixed at the first read


def _see_ship(s: DeliverContractState, ship: Ship) -> None:
    nav = ship.nav
    s.location, s.nav_status = nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    if s.allow_jump and s.home is None:
        s.home = s.location
    _see_cargo(s, ship.cargo)


def _see_cargo(s: DeliverContractState, cargo: ShipCargo) -> None:
    s.cargo = {item.symbol: item.units for item in cargo.inventory}


def _see_contract(s: DeliverContractState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise DeliverError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT takes deliveries")
    if not contract.accepted:
        raise DeliverError(f"contract {contract.id} is not accepted")
    s.terms = [t for t in contract.terms.deliver or [] if t.tradeSymbol == s.good]
    if not s.terms:
        raise DeliverError(f"contract {contract.id} does not ask for {s.good}")


def _fulfilled(s: DeliverContractState) -> int:
    return sum(t.unitsFulfilled for t in s.terms)


def _pick(s: DeliverContractState) -> tuple[ContractOrder, int] | None:
    """The first open term to deliver to and how many units, from the cargo and the contract as last read."""
    allowed = None if s.target is None else s.target - _fulfilled(s)
    for term in s.terms:
        units = min(term.unitsRequired - term.unitsFulfilled, s.cargo.get(s.good, 0))
        if allowed is not None:
            units = min(units, allowed)
        if units > 0:
            return term, units
    return None


def _next(s: DeliverContractState) -> Outcome:
    picked = _pick(s)
    if picked is None:
        return _go_home(s)
    dest = picked[0].destinationSymbol
    if s.location != dest or s.nav_status != "DOCKED":
        return Call(TravelState(ship=s.ship, dest=dest, dock=True, allow_burn=s.burn, time_value=s.time_value,
                                allow_jump=s.allow_jump, via=s.via), then=DeliverPhase.ARRIVED)
    return DeliverPhase.DELIVER


def _go_home(s: DeliverContractState) -> Outcome:
    """Done delivering: a ship that jumped to the contract's system goes back to where it started."""
    if s.home is None or s.location is None or system_of(s.location) == system_of(s.home):
        return None
    return Call(TravelState(ship=s.ship, dest=s.home, dock=False, allow_burn=s.burn, time_value=s.time_value,
                            allow_jump=True, via=s.back), then=DeliverPhase.HOME)
