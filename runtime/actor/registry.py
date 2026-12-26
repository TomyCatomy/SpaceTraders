"""The Actor base class, the registry of actors by state kind, and the retry backoff."""
from enum import StrEnum
from typing import Any, ClassVar, Generic

from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor.context import S, Step, StepContext
from runtime.state import BaseState

_ACTORS: dict[str, type["Actor"]] = {}


class Actor(Generic[S]):
    """
    Subclass to define an actor:

        class NavigateTo(Actor[NavigateState]):
            State = NavigateState
            steps = {NavigatePhase.ORBIT: orbit, ...}   # must cover every phase

    Class attributes:
    - `priority`: API priority of requests made while this actor is the top-level actor.
    - `priority_for`: that priority for one state (default `priority`), asked before every step.
    - `max_failures`: consecutive failures of one step before the actor is marked FAILED. Transient transport
      errors (`client/errors.py` `is_transient_error`) are retried without end and not counted.
    - `is_permanent`: whether a step error can never succeed on retry; the node then fails at once instead of
      retrying. Defaults to the API's permanent error codes (`client/errors.py`).
    - `reconcile`: optional async (state, ctx) -> None, run before the first step after loading from storage and
      after every failed step. It must bring the state in line with the server (e.g. by fetching the ship), since
      the server may have applied a request whose response we never processed.
    """
    State: ClassVar[type[BaseState]]
    steps: ClassVar[dict[StrEnum, Step]]
    priority: ClassVar[int] = Priority.MOVEMENT
    max_failures: ClassVar[int] = 5

    @classmethod
    def priority_for(cls, state: Any) -> int:
        return cls.priority

    @staticmethod
    async def reconcile(state: Any, ctx: StepContext) -> None:
        return None

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        state_type = cls.__dict__.get("State")
        if state_type is None:
            return  # abstract intermediate class
        kind = state_type.model_fields["kind"].default
        if not kind:
            raise TypeError(f"{cls.__name__}.State must declare a `kind` default")
        _check_steps(cls, state_type)
        _ACTORS[kind] = cls


def _check_steps(cls: type, state_type: type[BaseState]) -> None:
    phases = set(state_type.phase_type())
    missing = phases - set(cls.steps)
    extra = set(cls.steps) - phases
    if missing or extra:
        raise TypeError(f"{cls.__name__}.steps must cover exactly the phases of {state_type.__name__}; "
                        f"missing {sorted(missing)}, unknown {sorted(extra)}")


def actor_for(state: BaseState) -> type[Actor]:
    try:
        return _ACTORS[state.kind]
    except KeyError:
        raise LookupError(f"no actor registered for state kind {state.kind!r}") from None


def backoff_seconds(failures: int) -> float:
    return min(60.0, 2.0 ** min(failures, 10))
