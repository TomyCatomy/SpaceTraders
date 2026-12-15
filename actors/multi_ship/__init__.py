"""
Multi-ship actors: one actor template run once on each ship of a set that can change while it runs.

A `MultiShipState` (kind `multi_ship`) is a pool. It is created with an actor `template` (any state with a `ship`
field), ship `prerequisites` (`ShipPrerequisites`: what a ship must have to join) and its first ships, and runs a copy
of the template on each ship: a fresh copy of the template state with the ship filled in and a new actor id
(`with_ship`), spawned as its own child actor (`Spawn(wait="any")`, so the pool wakes whenever one ends). A copy runs
once and is not repeated; its ship then stays in the pool, idle, until the pool ends. Except a copy that ends DONE
out of work (`BaseState.out_of_work()`, e.g. a trade run that found no paying route): it runs again on its ship
after NO_WORK_RERUN (`reruns`), and the ship is idle (lendable) meanwhile, so such a pool goes on until its ships
are removed or moved. The pool ends once every copy has ended, no rerun waits and no ship is on loan (`lent`: ships
the dispatcher lent out, see `remove_ships(lend=True)`): DONE if all of its ships' copies ended DONE, else FAILED
(each ship's outcome is in `outcomes`). Copies of removed ships do not count. Cancelling the pool cancels its copies.

`CyclicalMultiShipState` (kind `multi_ship_cyclical`) only takes a `CyclicalState` template (actors/cyclical.py),
so each copy is one cycle of a ship's work. Each ship may get its own init actor (`inits`, given with `start_cyclical`
or `add_ships`), e.g. a trip from wherever that ship is to where the cycle starts; its copy runs it as the cycle's
`init` part (`prepare=INIT`). It is the base for running cyclical actors on several ships: deciding
whether and how a ship runs another cycle will move from the cyclical actor to this pool (see docs/architecture.md).

`MultiShipControl` moves ships in and out of running pools:
- `add_ships(actor_id, ids)`: the ships join; the pool leases them at once and starts a copy on each.
- `remove_ships(actor_id, ids)` / `remove_ship_count(actor_id, n)`: ships leave (by count the pool picks:
  `removal_order`); returns their ids. Their running copies are cancelled, except with `allow_finish_task=True`
  (cyclical pools only): a copy that is in the middle of its task (the cycle's main actor) when its ship is picked is
  let finish the task, and the cycle then ends. The call returns once every removed ship is free (no actor holds a
  lease on it), so the caller can hand them to another actor at once; with a task finishing, that can take as long
  as the task. With `lend=True` the ships are lent out: the pool keeps them in `lent` and does not end until
  `add_ships` gives them back (a copy then starts on each, as on any added ship) or `unlend(actor_id, ids)` gives
  them up.

Every erroneous call raises an `AllocationError` and changes nothing (all or nothing): an unknown ship, a ship that
does not meet the prerequisites, a ship another actor holds (`ShipLeased`), a ship already in the pool, removing a
ship the pool does not hold (`ShipNotHeld`), removing more ships than it holds (`NotEnoughShips`), a negative count,
duplicate ids, `allow_finish_task` on a pool that is not cyclical, or an actor that is not a running pool.

How the interface works: each call is one `Supervisor.update` change, applied between two of the pool's steps, that
checks everything, updates the pool's lease in the Supervisor's `LeaseTable` and the state together, and is saved
with the state (the store mirrors the lease in the same transaction). Changes are applied one at a time, so
concurrent calls cannot pick the same ship. The pool claims every ship in `ships` (`claims()`), and its copies hold
them on loan (runtime/leases.py). A removed ship's running copy is then released with a change of its own, applied
between two of the copy's steps, so whether it is in its task is decided at one point and cannot change meanwhile:
let finish (`request_stop`) or cancel. Until the pool sees that copy end, its id stays in `dropped` (with the flag);
a pool reloaded after a crash releases what is left there again (`reconcile`), so a removed ship never keeps working
for a pool that let it go.

The vision (docs/architecture.md, "Ship allocation by utility"): an allocator moves ships between pools and jobs by
a utility score. This module is the mechanism it will use; there is no allocator yet. Meanwhile a person moves ships
with the dispatcher's allocation commands (runtime/control/allocation.py, HQ's /pools routes), which call this.
"""
from actors.multi_ship.actor import CyclicalMultiShipActor, MultiShipActor
from actors.multi_ship.control import MultiShipControl
from actors.multi_ship.errors import (
    AllocationError,
    NotAPool,
    NotEnoughShips,
    PrerequisitesNotMet,
    ShipAlreadyHeld,
    ShipLeased,
    ShipNotHeld,
    UnknownShip,
)
from actors.multi_ship.members import removal_order
from actors.multi_ship.prerequisites import ShipPrerequisites
from actors.multi_ship.state import NO_WORK_RERUN, CyclicalMultiShipState, MultiShipState

__all__ = [
    "AllocationError", "CyclicalMultiShipActor", "CyclicalMultiShipState", "MultiShipActor", "MultiShipControl",
    "MultiShipState", "NO_WORK_RERUN", "NotAPool", "NotEnoughShips", "PrerequisitesNotMet", "ShipAlreadyHeld",
    "ShipLeased", "ShipNotHeld", "ShipPrerequisites", "UnknownShip", "removal_order",
]
