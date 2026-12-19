"""The DeliverContract actor, its steps, and the `deliver` job."""
from typing import Any

from actors.deliver.state import (
    DeliverContractState,
    DeliverError,
    DeliverPhase,
    _fulfilled,
    _next,
    _pick,
    _see_cargo,
    _see_contract,
    _see_ship,
)
from actors.fetch import FetchContractState, FetchShipState
from actors.jobs import JOBS, ShipInfo
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import finished_sub
from runtime.writeback import note_response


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


async def came_home(s: DeliverContractState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return None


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
        DeliverPhase.HOME: came_home,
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
