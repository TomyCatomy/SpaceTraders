"""
Persistent actor state.

Everything an actor needs to resume after a restart lives on its state object, never in a coroutine's locals.
States form a tree: a node that has called a sub-actor holds the child's state in `sub`, so the whole tree is saved
and loaded as one document.
"""
import json
from datetime import datetime
from enum import StrEnum
from typing import Any, Iterator, TypeVar
from uuid import uuid4

from pydantic import BaseModel, Field, SerializeAsAny, field_validator


class Status(StrEnum):
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"  # stopped on request (`Supervisor.cancel`); kept as history like DONE and FAILED


_STATE_TYPES: dict[str, type["BaseState"]] = {}

S = TypeVar("S", bound="BaseState")


class BaseState(BaseModel):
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
        if isinstance(value, dict):
            return state_from_dict(value)
        return value

    @field_validator("spawned", mode="before")
    @classmethod
    def _load_spawned(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [state_from_dict(v) if isinstance(v, dict) else v for v in value]
        return value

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

    def walk(self) -> Iterator["BaseState"]:
        node: BaseState | None = self
        while node is not None:
            yield node
            node = node.sub


def cancel_tree(state: BaseState) -> None:
    """Mark every unfinished node of a top-level state CANCELLED (no-op on a finished state)."""
    if state.finished:
        return
    for node in state.walk():
        if not node.finished:
            node.status = Status.CANCELLED
            node.last_error = "cancelled"
            node.busy_until = None
            node.awaiting_nudge = False
    state.paused = False


class ChildFailed(Exception):
    """
    A called sub-actor (or spawned child) ended FAILED or CANCELLED. Raised by `finished_sub` and
    `finished_children`; fails the parent's step without retrying.
    """


def finished_sub(state: BaseState, expected: type[S], allow_failed: bool = False) -> S:
    """The finished sub-actor of `state`, typed. Use it in the step a `Call` resumes at."""
    sub = state.sub
    if not isinstance(sub, expected) or not sub.finished:
        raise TypeError(f"expected a finished {expected.__name__} sub-actor, found {type(sub).__name__}")
    if sub.status is not Status.DONE and not allow_failed:
        raise ChildFailed(f"{sub.kind} {sub.status.lower()}: {sub.last_error}")
    return sub


def finished_children(state: BaseState, expected: type[S], allow_failed: bool = False) -> list[S]:
    """The final states of the actors `state` spawned, in spawn order. Use it in the step a `Spawn` continues at."""
    children = state.spawned
    if not children or not all(isinstance(c, expected) and c.finished for c in children):
        raise TypeError(f"expected finished {expected.__name__} children, found {[type(c).__name__ for c in children]}")
    failed = [c for c in children if c.status is not Status.DONE]  # FAILED or CANCELLED
    if failed and not allow_failed:
        raise ChildFailed("; ".join(f"{c.kind} {c.actor_id} {c.status.lower()}: {c.last_error}" for c in failed))
    return children


def newly_finished_children(state: BaseState, expected: type[S], allow_failed: bool = False) -> list[S]:
    """
    For a node waiting with `Spawn(..., wait="any")`: the children that finished since its last step, in spawn order
    (empty when it woke because `busy_until` passed). Their ids leave `children` when this step commits; the others
    keep running and are waited for again. Raises ChildFailed for a FAILED or CANCELLED one unless `allow_failed`.
    """
    children = state.spawned
    if not all(isinstance(c, expected) and c.finished for c in children):
        raise TypeError(f"expected finished {expected.__name__} children, found {[type(c).__name__ for c in children]}")
    failed = [c for c in children if c.status is not Status.DONE]
    if failed and not allow_failed:
        raise ChildFailed("; ".join(f"{c.kind} {c.actor_id} {c.status.lower()}: {c.last_error}" for c in failed))
    return children


def running_children(state: BaseState) -> list[str]:
    """Ids of the spawned children still running (or not yet seen finished): `children` minus `spawned`."""
    done = {c.actor_id for c in state.spawned}
    return [c for c in state.children if c not in done]


def state_from_dict(data: dict[str, Any]) -> BaseState:
    kind = data.get("kind")
    state_type = _STATE_TYPES.get(kind)
    if state_type is None:
        raise ValueError(f"unknown state kind {kind!r}; is the module defining it imported?")
    return state_type.model_validate(data)


def state_from_json(raw: str | bytes) -> BaseState:
    return state_from_dict(json.loads(raw))
