"""
The dispatcher's public control API: what may be asked of the long-running dispatcher (operations, ships, rules) and
what it reports. The dispatcher (actors/dispatcher, `Dispatcher`) implements `DispatcherControl`; front ends (the
HTTP headquarters app, the startup script) hold a reference to the dispatcher instance and call it. The dispatcher
never imports or knows about its callers.

Commands are pydantic models (`parse_command(json)`), so a front end can pass requests through as they are. Everything
runs in one process on one event loop: commands are calls, not stored rows; what survives a restart is their effect
(an actor row, a paused flag on a state, a stored policy). Expected failures come back as `ok=False` with `error`;
`execute` does not raise for them; `error_kind` (`ErrorKind`) classifies them for front ends.

Operation commands (`operations.py`; design: docs/design/operations.md): `StartOperation` (a kind by its roles, with
`{buy}` entries), `AddMembers`, `RemoveMembers`, `MoveMembers` (by role, any kind, through its members protocol),
`StopOperation` (ships held, or idle with `release`) and `UpdateOperation` (title, labels, live params, target).
Automation (`automation.py`): `AddRule`, `UpdateRule`, `DeleteRule`, `OrderRules`, `SetAutomation` edit the policy's
rules one by one. Ships (`allocation.py`): `HoldShips` / `ReleaseShips`. Extraction sites (`extraction.py`):
`SetExtractionSale`, `RemoveExtractionSite`. Ship orders (`buying.py`): `BuyShipsOrder` buys ships and hands each one,
as it is bought, to a job, a hold or an operation (`then`; actors/dispatcher/handover.py).
`CommandResult.ships` / `finishing` report what moved. See docs/architecture.md, "Control seam".

Actors (`commands.py`): `StartActor(state={...})` starts a top-level actor from a state as JSON (`kind` picks the
class; ok=False if the kind is unknown, the state does not validate, is not RUNNING, reuses an `actor_id` or claims a
ship another actor holds); `PauseActor`, `ResumeActor` and `CancelActor` (what the operation routes call; implemented
by the Supervisor: they take effect between steps, recursively over the spawned actors, and keep the rows). Pause
keeps the leases and survives a restart; cancel releases them and nothing in the game is undone.

`SupervisorControl` implements the actor commands over a bare Supervisor (the others: ok=False, unsupported); the
`Dispatcher` extends it with the operation, rule and ship commands and the views.
"""
from runtime.control.allocation import ALLOCATION_COMMANDS, HoldShips, ReleaseShips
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
    StartActor,
    parse_command,
)
from runtime.control.dispatcher_control import DispatcherControl
from runtime.control.errors import code_of, failure, request
from runtime.control.extraction import EXTRACTION_COMMANDS, RemoveExtractionSite, SetExtractionSale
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
    "ALLOCATION_COMMANDS", "BUY_COMMANDS", "BuyShipsOrder", "EXTRACTION_COMMANDS", "SetExtractionSale",
    "RemoveExtractionSite", "CancelActor", "Command", "CommandResult", "Conflict", "DispatcherControl", "ErrorKind",
    "HoldShips", "PauseActor", "ReleaseShips", "ResumeActor", "StartActor", "SupervisorControl", "parse_command",
]
