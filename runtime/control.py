"""
Control seam between a front end (the HTTP "headquarters" app) and the side that runs actors (Supervisor, dispatcher).

The front end parses requests into `Command`s (`parse_command(json)`) and calls a `Headquarters`; it never touches
the Supervisor or the store directly. The running side implements `Headquarters`. Both live in one process on one
event loop, so this is a plain in-process interface; commands are not stored (no commands table): what must survive
a restart is the effect of a command (an actor row, a paused flag on a state, a stored policy), not the command.

Commands and their intended semantics:
- `StartActor(state={...})`: start a new top-level actor from a state as JSON (`kind` picks the class; its module
  must be imported). Fails (ok=False) if the kind is unknown, the state does not validate, or it claims a ship
  another actor holds (LeaseConflict). Returns the new `actor_id`.
- `PauseActor(actor_id)`: the actor finishes the step it is in, then runs no further step until resumed. It stays
  RUNNING and keeps its leases (it still owns its ship), and stays paused across a restart (a persisted flag).
  Pausing a parent does not pause the actors it spawned.
- `ResumeActor(actor_id)`: undo a pause; the actor reconciles (its ship may have changed meanwhile) and continues.
- `CancelActor(actor_id)`: stop the actor and every actor it spawned, and release their leases.
- `SetPolicy(policy={...})`: hand settings to the dispatcher, which validates and interprets them.

`SupervisorHeadquarters` is the trivial implementation over a bare Supervisor: start, cancel (currently
`Supervisor.remove()`, which also deletes the rows) and snapshots. The Supervisor has no pause yet and there is no
dispatcher, so pause, resume and set_policy answer ok=False; the dispatcher workstream implements them.
"""
from typing import Annotated, Any, Literal, Protocol

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from runtime.leases import LeaseConflict
from runtime.state import state_from_dict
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


class CommandResult(BaseModel):
    ok: bool
    actor_id: str | None = None
    error: str | None = None


class Headquarters(Protocol):
    async def execute(self, command: Command) -> CommandResult:
        """Carry out a command. Expected failures are reported as ok=False, not raised."""

    def actors(self) -> list[dict[str, Any]]:
        """Live state of every running actor, JSON-ready (`Supervisor.snapshot()`)."""

    def leases(self) -> dict[str, list[str]]:
        """resource -> actors holding it."""


class SupervisorHeadquarters:
    """Headquarters over a bare Supervisor: start, cancel and snapshots only."""

    def __init__(self, supervisor: Supervisor):
        self._supervisor = supervisor

    async def execute(self, command: Command) -> CommandResult:
        if isinstance(command, StartActor):
            try:
                state = state_from_dict(command.state)
                self._supervisor.add(state)
            except (ValueError, ValidationError, LeaseConflict) as error:  # unknown kind, bad state, ship taken
                return CommandResult(ok=False, error=f"{type(error).__name__}: {error}")
            return CommandResult(ok=True, actor_id=state.actor_id)
        if isinstance(command, CancelActor):
            await self._supervisor.remove(command.actor_id)
            return CommandResult(ok=True, actor_id=command.actor_id)
        return CommandResult(ok=False, error=f"{command.type} is not supported yet")

    def actors(self) -> list[dict[str, Any]]:
        return self._supervisor.snapshot()

    def leases(self) -> dict[str, list[str]]:
        return self._supervisor.leases.snapshot()
