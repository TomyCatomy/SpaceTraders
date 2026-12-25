"""BaseState, the persistent state every actor runs on, and its Status."""
import json
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Iterator, TypeVar
from uuid import uuid4

from pydantic import BaseModel, Field, SerializeAsAny, field_validator

from runtime.state import progress
from runtime.state.hooks import ShipHooks
from runtime.state.protocol import MembersProtocol


class Status(StrEnum):
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"  # stopped on request (`Supervisor.cancel`); kept as history like DONE and FAILED


_STATE_TYPES: dict[str, type["BaseState"]] = {}
S = TypeVar("S", bound="BaseState")


class BaseState(ShipHooks, MembersProtocol, BaseModel):
    """
    Base for every actor state. Subclasses declare their own `kind` (a unique string literal, used to load the right
    class back from storage) and `phase` (a StrEnum of the steps it can be in):

        class NavigateState(BaseState):
            kind: Literal["navigate"] = "navigate"
            phase: NavigatePhase = NavigatePhase.ORBIT
    """
    kind: str = ""
    schema_version: int = 1  # subclasses bump the default when they change incompatibly; see docs/architecture.md

    actor_id: str = Field(default_factory=lambda: uuid4().hex)
    phase: StrEnum
    status: Status = Status.RUNNING
    busy_until: datetime | None = None  # the runner sleeps until then before running the next step
    # Set by a step: run no further step until the actor is nudged (`Supervisor.nudge`) or `busy_until` passes, if
    # set. For actors that wait on events, like the dispatcher. A nudge during the step that sets it counts, and a
    # resumed actor reconciles without waiting (a nudge may have been lost). Cleared by a failure: backoff is a timer.
    # A node waiting for any spawned child (`wait="any"`) that also sets it wakes on a nudge too.
    awaiting_nudge: bool = False
    paused: bool = False  # top-level only: set by `Supervisor.pause`; no step runs until `Supervisor.resume`
    failures: int = 0  # consecutive failed attempts of the current step
    outages: int = 0  # ... and the transient transport errors among them, counted apart: they never fail it
    last_error: str | None = None
    # Why the last attempt failed, for a parent deciding what to do about a FAILED child (`allow_failed=True`):
    error_code: int | None = None  # the API error code, if the error came from the API
    failed_permanently: bool = False  # FAILED at once on a permanent error, rather than after max_failures retries
    waiting_for: str | None = None  # live only: the API request this actor is queued on (never meaningful on disk)
    sub: SerializeAsAny["BaseState"] | None = None  # called sub-actor; kept after it finishes until consumed
    resume: str | None = None  # phase to continue at when `sub` finishes
    parent_id: str | None = None  # set on spawned actors: the top-level actor that spawned them
    children: list[str] = []  # spawned actors this node waits for before running its current phase
    # Wait for any one of `children` (`Spawn(..., wait="any")`) rather than all; also wakes when `busy_until` passes.
    wait_any: bool = False
    # Final states of finished children, present only while the phase consumes them: all of them after a
    # `wait="all"` wait, the ones that finished since the last step after a `wait="any"` wait (maybe none).
    spawned: list[SerializeAsAny["BaseState"]] = []
    # Top-level only, stamped by the runner (runtime/state/progress.py): when a step last changed the progress
    # marker, the recent markers, and the steps run since without progress.
    progress_at: datetime | None = None
    progress_seen: list[str] = []
    idle_steps: int = 0
    progress_ignores: ClassVar[frozenset[str]] = frozenset()  # fields recomputed each round: not progress

    @classmethod
    def __pydantic_init_subclass__(cls, **kwargs: Any) -> None:
        super().__pydantic_init_subclass__(**kwargs)
        kind = cls.model_fields["kind"].default
        if not kind:
            return  # abstract intermediate class
        existing = _STATE_TYPES.get(kind)
        if existing is not None and existing.__qualname__ != cls.__qualname__:
            raise TypeError(f"state kind {kind!r} already used by {existing.__qualname__}")
        _STATE_TYPES[kind] = cls

    @classmethod
    def phase_type(cls) -> type[StrEnum]:
        return cls.model_fields["phase"].annotation

    @field_validator("sub", mode="before")
    @classmethod
    def _load_sub(cls, value: Any) -> Any:
        return state_from_dict(value) if isinstance(value, dict) else value

    @field_validator("spawned", mode="before")
    @classmethod
    def _load_spawned(cls, value: Any) -> Any:
        return [state_from_dict(v) if isinstance(v, dict) else v for v in value] if isinstance(value, list) else value

    @property
    def finished(self) -> bool:
        return self.status is not Status.RUNNING

    def active_path(self) -> list["BaseState"]:
        """This node down to the node that runs next: the deepest one whose sub-actor is absent or finished."""
        path = [self]
        while path[-1].sub is not None and not path[-1].sub.finished:
            path.append(path[-1].sub)
        return path

    def claims(self) -> set[str]:
        """Resources this node needs exclusively while it runs, e.g. `{ship_lease(self.ship)}` (runtime/leases.py)."""
        return set()

    def tree_claims(self) -> set[str]:
        """Claims of this node and every sub-actor it has called: what its top-level actor must lease."""
        return set().union(*(node.claims() for node in self.walk()))

    def pending_parts(self) -> list["BaseState"]:
        """Templates of sub-actors this node will still `Call` (a composite actor's parts not started yet). Changes for
        a part may be written into them too (runtime/parts.py). None by default."""
        return []

    def done_parts(self) -> list["BaseState"]:
        """Final states of the sub-actors this node has finished and kept, in order. None by default."""
        return []

    def progress_marker(self) -> str:
        """A hash of what this tree has got done (runtime/state/progress.py); the same while it makes no progress."""
        return progress.tree_marker(self)

    def parked(self) -> str | None:  # where this node waits by design (never stalled, listed under `parked`)
        return None

    def progress_note(self) -> str | None:
        """Why this node is not getting on, in a few words, for the stalled view (e.g. what a contract waits for)."""
        return None

    def walk(self) -> Iterator["BaseState"]:
        node: BaseState | None = self
        while node is not None:
            yield node
            node = node.sub


def state_from_dict(data: dict[str, Any]) -> BaseState:
    kind = data.get("kind")
    state_type = _STATE_TYPES.get(kind)
    if state_type is None:
        raise ValueError(f"unknown state kind {kind!r}; is the module defining it imported?")
    return state_type.model_validate(data)


def state_from_json(raw: str | bytes) -> BaseState:
    return state_from_dict(json.loads(raw))
