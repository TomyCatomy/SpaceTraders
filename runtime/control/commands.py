"""The commands a front end sends, and their results."""
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from runtime.control.allocation import (
    AddShips,
    AssignJob,
    HoldShips,
    MoveShips,
    ReleaseShips,
    RemoveShips,
    StartPool,
)
from runtime.control.automation import AddRule, DeleteRule, OrderRules, SetAutomation, UpdateRule
from runtime.control.buying import BuyShipsOrder
from runtime.control.extraction import (
    AddExtractionShips,
    MoveExtractors,
    RemoveExtractionShips,
    RemoveExtractionSite,
    SetExtractionSale,
)
from runtime.control.operations import (
    AddMembers,
    MoveMembers,
    RemoveMembers,
    StartOperation,
    StopOperation,
    UpdateOperation,
)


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


Command = Annotated[StartActor | PauseActor | ResumeActor | CancelActor | SetPolicy | StartPool | AddShips | RemoveShips
                    | MoveShips | HoldShips | ReleaseShips | AssignJob | AddExtractionShips | RemoveExtractionShips
                    | MoveExtractors | SetExtractionSale | RemoveExtractionSite
                    | StartOperation | AddMembers | RemoveMembers | MoveMembers | StopOperation | UpdateOperation
                    | AddRule | UpdateRule | DeleteRule | OrderRules | SetAutomation
                    | BuyShipsOrder, Field(discriminator="type")]


_COMMAND = TypeAdapter(Command)


def parse_command(data: str | bytes | dict[str, Any]) -> Command:
    """A Command from JSON text or a dict; raises pydantic.ValidationError."""
    if isinstance(data, dict):
        return _COMMAND.validate_python(data)
    return _COMMAND.validate_json(data)


class ErrorKind(StrEnum):
    """Why a command failed, for front ends to act on (e.g. HTTP 404 / 409 / 422 / 503 / 501)."""
    NOT_FOUND = "not_found"  # no such actor (or ship)
    CONFLICT = "conflict"  # the actor or a resource is not in a state that allows it (lease held, finished, exists)
    INVALID = "invalid"  # the request itself is wrong (unknown kind or job, state or policy does not validate)
    UNAVAILABLE = "unavailable"  # the dispatcher has not been started
    UNSUPPORTED = "unsupported"  # not offered by this control object (SetPolicy without a dispatcher)


class Fix(BaseModel):
    """A ready-made request that would resolve an error (or that fits a state): send it as it is."""
    label: str
    method: str
    path: str
    body: Any = None


class Conflict(ValueError):
    """Raised by start checks when the request is valid but clashes with what exists (reported as CONFLICT). `code`,
    `blocked_by` (the actors in the way) and `fix` (requests that would resolve it) go into the `CommandResult`."""

    def __init__(self, message: str, code: str = "already_exists", blocked_by: list[str] | None = None,
                 fix: list[Fix] | None = None) -> None:
        super().__init__(message)
        self.code, self.blocked_by, self.fix = code, blocked_by or [], fix or []


class CommandResult(BaseModel):
    ok: bool
    actor_id: str | None = None  # the actor the command was about (the new one for StartActor)
    error: str | None = None  # why ok=False, as "<ExceptionType>: message" where an exception was the cause
    error_kind: ErrorKind | None = None  # set when ok=False
    actor_ids: list[str] = []  # every actor it changed: the actor and, for pause/resume/cancel, its spawned ones
    state: dict[str, Any] | None = None  # the actor's state after the command, JSON-ready
    ships: list[str] = []  # allocation commands: the ships moved, held, released or assigned
    finishing: list[str] = []  # removed ships whose copy is still finishing its task (held until it ends)
    cancelled: list[str] = []  # actors the command cancelled to free its ships (assign_job with replace)
    code: str | None = None  # set when ok=False: the stable name of the refusal (`runtime/control/errors.py`)
    fix: list[Fix] = []  # ok=False: ready-made requests that would resolve it (may be empty)
    blocked_by: list[str] = []  # ok=False: the actors (operations) or ships in the way
