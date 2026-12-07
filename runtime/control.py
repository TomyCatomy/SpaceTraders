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

`SupervisorControl` implements the actor commands over a bare Supervisor (SetPolicy: ok=False); the `Dispatcher`
extends it with policies and the ship view.
"""
import json
from enum import StrEnum
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from runtime.actor import actor_for
from runtime.events import EventBus
from runtime.leases import SHIP_PREFIX, LeaseConflict
from runtime.state import BaseState, state_from_dict
from runtime.supervisor import Supervisor


class StartActor(BaseModel):
    type: Literal["start"] = "start"
    state: dict[str, Any]  # a BaseState subclass as JSON, including its `kind`


class PauseActor(BaseModel):
    type: Literal["pause"] = "pause"
    actor_id: str


class ResumeActor(BaseModel):
    type: Literal["resume"] = "resume"
    actor_id: str


class CancelActor(BaseModel):
    type: Literal["cancel"] = "cancel"
    actor_id: str


class SetPolicy(BaseModel):
    type: Literal["set_policy"] = "set_policy"
    policy: dict[str, Any]


Command = Annotated[StartActor | PauseActor | ResumeActor | CancelActor | SetPolicy, Field(discriminator="type")]
_COMMAND = TypeAdapter(Command)


def parse_command(data: str | bytes | dict[str, Any]) -> Command:
    """A Command from JSON text or a dict; raises pydantic.ValidationError."""
    if isinstance(data, dict):
        return _COMMAND.validate_python(data)
    return _COMMAND.validate_json(data)


class ErrorKind(StrEnum):
    """Why a command failed, for front ends to act on (e.g. HTTP 404 / 409 / 422 / 503 / 501)."""
    NOT_FOUND = "not_found"  # no such actor
    CONFLICT = "conflict"  # the actor or a resource is not in a state that allows it (lease held, finished, exists)
    INVALID = "invalid"  # the request itself is wrong (unknown kind or job, state or policy does not validate)
    UNAVAILABLE = "unavailable"  # the dispatcher has not been started
    UNSUPPORTED = "unsupported"  # not offered by this control object (SetPolicy without a dispatcher)


class Conflict(ValueError):
    """Raised by start checks when the request is valid but clashes with what exists (reported as CONFLICT)."""


class CommandResult(BaseModel):
    ok: bool
    actor_id: str | None = None  # the actor the command was about (the new one for StartActor)
    error: str | None = None  # why ok=False, as "<ExceptionType>: message" where an exception was the cause
    error_kind: ErrorKind | None = None  # set when ok=False
    actor_ids: list[str] = []  # every actor it changed: the actor and, for pause/resume/cancel, its spawned ones
    state: dict[str, Any] | None = None  # the actor's state after the command, JSON-ready


class DispatcherControl(Protocol):
    async def execute(self, command: Command) -> CommandResult:
        """Carry out a command. Expected failures are reported as ok=False, not raised."""

    def actors(self) -> list[dict[str, Any]]:
        """Live state of every running (incl. paused) top-level actor, JSON-ready (`Supervisor.snapshot()`)."""

    def actor(self, actor_id: str) -> dict[str, Any] | None:
        """One top-level actor's state, live if running, else as stored (finished ones too); None if unknown."""

    def leases(self) -> list[dict[str, Any]]:
        """
        Every lease, from the persisted `leases` table joined with the cache's copy of the ship. One dict each:
        resource, ship (symbol, or None for a non-ship resource), actor_id, actor_kind, actor_paused,
        ship_data (cached Ship JSON or None), ship_fetched_at (ISO time or None).
        """

    def ships(self) -> list[dict[str, Any]]:
        """Every ship as of the dispatcher's last scan, with lease holder and assignment ([] without a dispatcher)."""

    def policy(self) -> dict[str, Any]:
        """The dispatcher's current policy ({} without a dispatcher)."""

    def jobs(self) -> list[dict[str, str]]:
        """The job kinds a policy may use: name and description ([] without a dispatcher)."""

    def rescan(self) -> None:
        """Ask the dispatcher to scan the ships now (no-op without a dispatcher)."""


class SupervisorControl:
    """The actor commands and snapshots over a Supervisor. The Dispatcher extends it; alone it has no policy."""

    def __init__(self, supervisor: Supervisor):
        self._supervisor = supervisor

    async def execute(self, command: Command) -> CommandResult:
        if isinstance(command, StartActor):
            return self._start(command)
        if isinstance(command, (PauseActor, ResumeActor, CancelActor)):
            return await self._control(command)
        return CommandResult(ok=False, error=f"{command.type} is not supported without a dispatcher",
                             error_kind=ErrorKind.UNSUPPORTED)

    def _check_start(self, command: StartActor, state: BaseState) -> None:
        """Raise ValueError (or LookupError) if `state` may not be started. Subclasses add their own checks."""
        actor_for(state)
        if state.finished:
            raise ValueError(f"a new actor must be RUNNING, not {state.status.value}")
        if self._supervisor.get(state.actor_id) is not None:
            raise Conflict(f"actor {state.actor_id} already exists")

    def _start(self, command: StartActor) -> CommandResult:
        try:
            state = state_from_dict(command.state)
            self._check_start(command, state)
            self._supervisor.add(state)
        except (ValueError, LookupError, ValidationError, LeaseConflict) as error:
            kind = ErrorKind.CONFLICT if isinstance(error, (Conflict, LeaseConflict)) else ErrorKind.INVALID
            return CommandResult(ok=False, error=f"{type(error).__name__}: {error}", error_kind=kind)
        return CommandResult(ok=True, actor_id=state.actor_id, actor_ids=[state.actor_id],
                             state=state.model_dump(mode="json"))

    async def _control(self, command: PauseActor | ResumeActor | CancelActor) -> CommandResult:
        actor_id = command.actor_id
        current = self._supervisor.get(actor_id)
        if current is None:
            return CommandResult(ok=False, actor_id=actor_id, error=f"unknown actor {actor_id}",
                                 error_kind=ErrorKind.NOT_FOUND)
        if current.finished:
            return CommandResult(ok=False, actor_id=actor_id, error=f"actor already finished ({current.status.value})",
                                 error_kind=ErrorKind.CONFLICT)
        operation = {"pause": self._supervisor.pause, "resume": self._supervisor.resume,
                     "cancel": self._supervisor.cancel}[command.type]
        try:
            states = await operation(actor_id)
        except (KeyError, RuntimeError) as error:  # vanished meanwhile, or stopped before the change applied
            kind = ErrorKind.NOT_FOUND if isinstance(error, KeyError) else ErrorKind.CONFLICT
            return CommandResult(ok=False, actor_id=actor_id, error=f"{type(error).__name__}: {error}",
                                 error_kind=kind)
        return CommandResult(ok=True, actor_id=actor_id, actor_ids=[s.actor_id for s in states],
                             state=states[0].model_dump(mode="json"))

    @property
    def events(self) -> EventBus:
        """The supervisor's event bus (runtime/events.py), for front ends that stream actor changes."""
        return self._supervisor.events

    def actors(self) -> list[dict[str, Any]]:
        return self._supervisor.snapshot()

    def actor(self, actor_id: str) -> dict[str, Any] | None:
        state = self._supervisor.get(actor_id)
        return None if state is None else state.model_dump(mode="json")

    def leases(self) -> list[dict[str, Any]]:
        return lease_snapshot(self._supervisor)

    def ships(self) -> list[dict[str, Any]]:
        return []

    def policy(self) -> dict[str, Any]:
        return {}

    def jobs(self) -> list[dict[str, str]]:
        return []

    def rescan(self) -> None:
        pass


def lease_snapshot(supervisor: Supervisor) -> list[dict[str, Any]]:
    """The persisted leases joined with the cache's ships (`store.lease_holders_with_ships()`), JSON-ready."""
    store = supervisor.store
    ships = {(row.ship, row.actor_id): row for row in store.lease_holders_with_ships()}
    out = []
    for resource, holders in store.leases().items():
        for actor_id in holders:
            ship = resource.removeprefix(SHIP_PREFIX) if resource.startswith(SHIP_PREFIX) else None
            row = ships.get((ship, actor_id))
            holder = supervisor.get(actor_id)
            cached = row.cached if row is not None else None
            out.append({"resource": resource, "ship": ship, "actor_id": actor_id,
                        "actor_kind": row.actor_kind if row is not None else (holder.kind if holder else None),
                        "actor_paused": bool(holder and holder.paused),
                        "ship_data": json.loads(cached.data) if cached is not None else None,
                        "ship_fetched_at": cached.fetched_at.isoformat() if cached is not None else None})
    return out
