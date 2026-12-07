"""
DeliverContract: the contract drop-off. Fly a ship to a PROCUREMENT contract's delivery waypoint for `good` and
deliver what it holds of it.

`DeliverContractState` (kind `contract_deliver`, a `DropOffState`, actors/supply.py): `ship`, `contract_id`, `good`,
`max_units` (None: as much as the terms still need and the ship holds). It neither buys nor collects anything: what is
not aboard is not delivered. Suppliers `Call` it at the end of the line; the `deliver` job runs it for an idle ship.

1. Read the ship (fresh), then the contract (fresh). With `max_units`, the first read of the contract fixes `target`:
   the total `unitsFulfilled` of the good's terms to stop at.
2. Pick the first open term of the good (unitsFulfilled < unitsRequired) that the target still allows. None: DONE.
3. Not docked at that term's `destinationSymbol`: `Call(TravelState(..., dock=True))`, then read the ship again (the
   trip may leave FUEL in the hold).
4. Deliver min(units held, units the term still needs, units the target still allows). The response's contract and
   cargo are taken over, and the next term is picked (step 2).

It claims only the ship: the consumer that runs a contract holds the contract's lease, and several drop-offs may
deliver to the same contract at once (the server counts each delivery).

Crash safety: every decision comes from the cargo and the contract's progress as last read, and the cap from the
fixed `target` (compared with the server's `unitsFulfilled`), never from a counter. After a failed or lost delivery
reconcile goes back to reading the ship and the contract, so a delivery applied unseen shows as cargo and
`unitsFulfilled` and is not repeated. Fails permanently (DeliverError) when the contract is not PROCUREMENT, is not
accepted, or does not ask for `good`.
"""
from enum import StrEnum
from typing import Any, Literal

from actors.fetch import FetchContractState, FetchShipState
from actors.jobs import JOBS, ShipInfo
from actors.supply import DropOffState
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.contracts.contract import Contract, ContractOrder
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


class DeliverError(Exception):
    """The contract cannot take these deliveries. Permanent: retrying cannot help."""


class DeliverPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_CONTRACT = "SAW_CONTRACT"
    ARRIVED = "ARRIVED"
    DELIVER = "DELIVER"


class DeliverContractState(DropOffState):
    kind: Literal["contract_deliver"] = "contract_deliver"
    phase: DeliverPhase = DeliverPhase.SHIP

    contract_id: str  # an accepted PROCUREMENT contract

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
        return None
    dest = picked[0].destinationSymbol
    if s.location != dest or s.nav_status != "DOCKED":
        return Call(TravelState(ship=s.ship, dest=dest, dock=True), then=DeliverPhase.ARRIVED)
    return DeliverPhase.DELIVER


async def fetch_ship(s: DeliverContractState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise DeliverError("no ship to deliver with")
    return Call(FetchShipState(ship=s.ship), then=DeliverPhase.SAW_SHIP)


async def saw_ship(s: DeliverContractState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    return Call(FetchContractState(contract_id=s.contract_id), then=DeliverPhase.SAW_CONTRACT)


async def saw_contract(s: DeliverContractState, ctx: StepContext) -> Outcome:
    _see_contract(s, finished_sub(s, FetchContractState).result)
    if s.max_units is not None and s.target is None:
        s.target = _fulfilled(s) + max(0, s.max_units)
    return _next(s)


async def arrived(s: DeliverContractState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return DeliverPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def deliver(s: DeliverContractState, ctx: StepContext) -> Outcome:
    term, units = _pick(s)
    result = await ctx.api.contracts.deliver(s.contract_id, s.ship, term.tradeSymbol, units)
    note_response(ctx, s.ship, result)
    _see_contract(s, result.contract)
    _see_cargo(s, result.cargo)
    s.dropped += units
    return _next(s)


class DeliverContract(Actor[DeliverContractState]):
    State = DeliverContractState
    steps = {
        DeliverPhase.SHIP: fetch_ship,
        DeliverPhase.SAW_SHIP: saw_ship,
        DeliverPhase.SAW_CONTRACT: saw_contract,
        DeliverPhase.ARRIVED: arrived,
        DeliverPhase.DELIVER: deliver,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, DeliverError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: DeliverContractState, ctx: StepContext) -> None:
        """A delivery may have been applied unseen: re-read the ship and the contract (`target` stays, so the cap
        holds). A finished sub-actor waiting to be consumed is the truth already; the other phases only read."""
        if s.sub is None and s.phase is DeliverPhase.DELIVER:
            s.phase = DeliverPhase.SHIP


# --- the `deliver` job (actors/jobs.py) ---------------------------------------------------------------------------

def deliver_job(ship: ShipInfo, params: dict[str, Any]) -> DeliverContractState | None:
    """
    Deliver what this ship holds of `good` to a contract. Params: `contract_id` and `good` (required), `max_units`.
    Declines ships with an empty hold; a ship holding none of the good gets a job that ends at once.
    """
    contract_id, good = params.get("contract_id"), params.get("good")
    if not contract_id or not good or ship.cargo_units <= 0:
        return None
    return DeliverContractState(ship=ship.symbol, contract_id=contract_id, good=good,
                                max_units=params.get("max_units"))


JOBS.register("deliver", deliver_job,
              "fly to a PROCUREMENT contract's destination and deliver the good on board for it "
              "(params: contract_id, good, max_units)")
