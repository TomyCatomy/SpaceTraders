"""Which actor `assign_job` with `replace` may cancel: a top-level actor commanding only this ship, nothing else."""
from actors.buy_ships import BuyShipsState
from actors.dispatcher.policy import DispatcherState
from actors.extraction import ExtractionState
from actors.multi_ship import MultiShipState, ShipLeased
from runtime.leases import SHIP_PREFIX, ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor


class NotReplaceable(ShipLeased):
    """The ship is held by an actor that `replace` does not cancel (a pool, an extraction, an order, several ships):
    the message names the command to use instead (CONFLICT)."""


def replaceable(supervisor: Supervisor, dispatcher: DispatcherState, ship: str) -> str | None:
    """The id of the one top-level actor `replace` would cancel to free `ship` (None: nobody holds it). Raises
    NotReplaceable, naming the way to free the ship, for anything else."""
    _check_dispatcher(dispatcher, ship)
    holders = [supervisor.get(actor_id) for actor_id in supervisor.leases.holders(ship_lease(ship))]
    holders = [state for state in holders if state is not None]
    if not holders:
        return None
    nested = next((state for state in holders if state.parent_id is not None), None)
    if nested is not None:
        raise NotReplaceable(_inside(supervisor.get(nested.parent_id), nested, ship))
    [holder] = holders  # unrelated top-level actors never share a lease
    _check_holder(supervisor, holder, ship)
    return holder.actor_id


def _check_dispatcher(d: DispatcherState, ship: str) -> None:
    if ship in d.replacements:
        raise NotReplaceable(f"{ship} is already being replaced (cancelling {d.replacements[ship].cancel})")
    if ship in d.handovers:
        raise NotReplaceable(f"{ship} is being handed over by {d.handovers[ship].buyer}; try again in a moment")
    if ship in d.loans:
        loan = d.loans[ship]
        raise NotReplaceable(f"{ship} is lent from pool {loan.pool} to {loan.borrower}: cancel the borrower, or take "
                             f"it out of the pool (remove_ships, POST /pools/{loan.pool}/ships/remove)")


def _inside(parent: BaseState | None, child: BaseState, ship: str) -> str:
    """Why a ship run by a spawned actor (a pool copy, a scout probe of ScoutMarkets, ...) is not replaced."""
    if isinstance(parent, MultiShipState):
        return (f"{ship} is in pool {parent.actor_id}: take it out with remove_ships (POST /pools/{parent.actor_id}"
                f"/ships/remove) or move it with move_ships (.../ships/move)")
    what = f"{parent.kind} {parent.actor_id}" if parent is not None else f"actor {child.parent_id}"
    return f"{ship} is run by {child.kind} {child.actor_id}, part of {what}: cancel that actor instead"


def _check_holder(supervisor: Supervisor, holder: BaseState, ship: str) -> None:
    name = f"{holder.kind} {holder.actor_id}"
    if isinstance(holder, MultiShipState):
        raise NotReplaceable(f"{ship} is in pool {holder.actor_id}: remove_ships (POST /pools/{holder.actor_id}"
                             f"/ships/remove)")
    if isinstance(holder, ExtractionState):
        raise NotReplaceable(f"{ship} is in extraction {holder.actor_id}: remove_extraction_ships (POST /extractions/"
                             f"{holder.actor_id}/ships/remove), after its cycle")
    if isinstance(holder, BuyShipsState):
        raise NotReplaceable(f"{ship} works for ship order {holder.actor_id}: wait for it, or cancel the order")
    others = sorted(c.removeprefix(SHIP_PREFIX) for c in holder.tree_claims() if c.startswith(SHIP_PREFIX))
    if others != [ship]:
        raise NotReplaceable(f"{name} commands several ships {others}: cancel it instead")
    if any(state.parent_id == holder.actor_id for state in supervisor.running()) or holder.ship_handovers():
        raise NotReplaceable(f"{name} runs other actors or is handing the ship over: cancel it instead")
