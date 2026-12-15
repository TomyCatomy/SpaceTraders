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

With `allow_jump` (and `via`, the gates to jump to in turn) the trip to the drop-off may cross systems (TravelTo
`allow_jump`); the position of the first read is kept as `home`, and after the last delivery a ship now in another
system flies back there (`back`: the gates of the way back). Used by the diversions of extraction operations of
another system (actors/contract_plan/xsys.py).

It claims only the ship: the consumer that runs a contract holds the contract's lease, and several drop-offs may
deliver to the same contract at once (the server counts each delivery).

Crash safety: every decision comes from the cargo and the contract's progress as last read, and the cap from the
fixed `target` (compared with the server's `unitsFulfilled`), never from a counter. After a failed or lost delivery
reconcile goes back to reading the ship and the contract, so a delivery applied unseen shows as cargo and
`unitsFulfilled` and is not repeated. Fails permanently (DeliverError) when the contract is not PROCUREMENT, is not
accepted, or does not ask for `good`.
"""
from actors.deliver.actor import DeliverContract, deliver_job
from actors.deliver.state import DeliverContractState, DeliverPhase

__all__ = [
    "DeliverContract", "DeliverContractState", "DeliverPhase", "deliver_job",
]
