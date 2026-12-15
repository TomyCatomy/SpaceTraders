"""
The dispatcher's public control API: what may be asked of the long-running dispatcher (start, pause, resume, cancel
actors; set its policy) and what it reports. The dispatcher (actors/dispatcher.py, `Dispatcher`) implements
`DispatcherControl`; front ends (e.g. the HTTP headquarters app) hold a reference to the dispatcher instance and call
it. The dispatcher never imports or knows about its callers.

Commands are pydantic models (`parse_command(json)`), so a front end can pass requests through as they are. Everything
runs in one process on one event loop: commands are calls, not stored rows; what survives a restart is their effect
(an actor row, a paused flag on a state, a stored policy). Expected failures come back as `ok=False` with `error`;
`execute` does not raise for them; `error_kind` (`ErrorKind`) classifies them for front ends.

Semantics (implemented by the Supervisor: `pause`, `resume`, `cancel`, runtime/supervisor.py):
- `StartActor(state={...})`: start a new top-level actor from a state as JSON (`kind` picks the class; its module
  must be imported). ok=False if the kind is unknown or has no actor, the state does not validate, is not RUNNING,
  reuses an existing `actor_id`, or claims a ship another actor holds (LeaseConflict). Returns the new `actor_id`.
- `PauseActor(actor_id)`: the actor finishes the step in flight, then runs no further step until resumed. It stays
  RUNNING, keeps its leases (it still owns its ship) and stays paused across a restart (`paused` on its state).
  Its called sub-actors are part of it and pause with it; the actors it spawned are paused too, recursively.
  Returns once all of them have stopped. Idempotent.
- `ResumeActor(actor_id)`: undo a pause (same tree); each actor reconciles before its next step, since its ship
  may have changed meanwhile. Idempotent.
- `CancelActor(actor_id)`: the actor finishes the step in flight, then every unfinished node of its tree becomes
  CANCELLED, its leases are released, and the same happens to the actors it spawned (parent first, so it never
  continues on its children's end). Rows are kept as history. Nothing in the game is undone: a ship in transit
  keeps flying and arrives; it is just no longer commanded. ok=False for an unknown or already finished actor.
- `SetPolicy(policy={...})`: replace the dispatcher's policy (validated by the dispatcher). Applied between two of
  its steps, saved, then it rescans at once.

Pause, resume and cancel take effect between steps, so they return within one step of the actor (a step makes at
most one API call, which may wait in the rate-limit queue).

Manual allocation (`allocation.py`; the Dispatcher only): `StartPool`, `AddShips`, `RemoveShips` and `MoveShips`
(by ids or a count) move ships into, out of and between multi-ship actors (pools); `HoldShips` / `ReleaseShips` keep
ships from the dispatcher or give them back (ships taken out of a pool are held by default); `AssignJob` starts a job
kind on a free ship by hand (with `replace`, cancelling the single-ship actor holding it first). Extraction
(`extraction.py`): `AddExtractionShips` (by role), `RemoveExtractionShips` and `MoveExtractors` change a running
extraction actor's ships, `SetExtractionSale` who sells a site's yield (actors/extraction, `ExtractionControl`).
Operation commands (`operations.py`): `AddMembers`, `RemoveMembers`, `MoveMembers` (by role, any kind, through its
members protocol), `StopOperation` (ships held, or idle with `release`) and `UpdateOperation` (title, labels).
Ship orders (`buying.py`): `BuyShipsOrder` buys ships and hands each one, as it is bought, to a job, a hold, a pool or
an extraction (`then`; actors/dispatcher/handover.py). `CommandResult.ships` / `finishing` report what moved. See
docs/architecture.md, "Control seam".

Automation (`automation.py`): `AddRule`, `UpdateRule`, `DeleteRule`, `OrderRules`, `SetAutomation` edit the policy's
rules one by one; a target is `UpdateOperation.target`.

`SupervisorControl` implements the actor commands over a bare Supervisor (SetPolicy and allocation: ok=False,
unsupported); the `Dispatcher` extends it with policies, the ship view, allocation and the pool views.
"""
from runtime.control.allocation import (
    ALLOCATION_COMMANDS,
    AddShips,
    AssignJob,
    HoldShips,
    MoveShips,
    ReleaseShips,
    RemoveShips,
    ShipsOrCount,
    StartPool,
)
from runtime.control.automation import (
    AUTOMATION_COMMANDS,
    AddRule,
    DeleteRule,
    OrderRules,
    SetAutomation,
    UpdateRule,
)
from runtime.control.buying import BUY_COMMANDS, BuyShipsOrder
from runtime.control.commands import (
    CancelActor,
    Command,
    CommandResult,
    Conflict,
    ErrorKind,
    Fix,
    PauseActor,
    ResumeActor,
    SetPolicy,
    StartActor,
    parse_command,
)
from runtime.control.dispatcher_control import DispatcherControl
from runtime.control.errors import code_of, failure, request
from runtime.control.extraction import (
    EXTRACTION_COMMANDS,
    AddExtractionShips,
    MoveExtractors,
    RemoveExtractionShips,
    RemoveExtractionSite,
    SetExtractionSale,
)
from runtime.control.operations import (
    OPERATION_COMMANDS,
    AddMembers,
    BuyDetail,
    BuyEntry,
    MoveMembers,
    RemoveMembers,
    SlotEntry,
    StartOperation,
    StopOperation,
    UpdateOperation,
)
from runtime.control.supervisor_control import SupervisorControl

__all__ = [
    "AUTOMATION_COMMANDS", "AddRule", "DeleteRule", "OrderRules", "SetAutomation", "UpdateRule",
    "OPERATION_COMMANDS", "AddMembers", "BuyDetail", "BuyEntry", "MoveMembers", "RemoveMembers", "SlotEntry",
    "StartOperation", "StopOperation", "UpdateOperation",
    "Fix", "code_of", "failure", "request",
    "ALLOCATION_COMMANDS", "BUY_COMMANDS", "BuyShipsOrder", "AddExtractionShips", "AddShips", "EXTRACTION_COMMANDS",
    "MoveExtractors", "SetExtractionSale",
    "RemoveExtractionShips", "RemoveExtractionSite", "AssignJob", "CancelActor", "Command", "CommandResult", "Conflict",
    "DispatcherControl", "ErrorKind", "HoldShips", "MoveShips", "PauseActor", "ReleaseShips", "RemoveShips",
    "ResumeActor", "SetPolicy", "ShipsOrCount", "StartActor", "StartPool", "SupervisorControl", "parse_command",
]
