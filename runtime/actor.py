"""
Actors are state machines: a state class plus a table of step functions, one per phase.

A step takes the state and a context, does one thing (normally one API call), and returns what happens next:
- a phase: continue there;
- `Call(child_state, then=phase)`: run a sub-actor to completion, then continue at `then`;
- `None`: this actor is done.

The runner, not the actor, owns the loop. Each step runs on a deep copy of the state and is committed (and saved)
only if it returns normally, so a step that fails half way leaves no partial changes. Locals of a step die when it
returns, so everything that must survive lives on the state by construction.
"""
import logging
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Awaitable, Callable, ClassVar, Generic, TypeVar

from client.errors import is_permanent_error
from client.scheduler import Priority, request_listener, request_priority
from runtime.clock import Clock, sleep_until
from runtime.state import BaseState, ChildFailed, Status

if TYPE_CHECKING:
    from client.client import Client
    from runtime.store import StateStore

log = logging.getLogger(__name__)

S = TypeVar("S", bound=BaseState)


@dataclass
class Call:
    """Step outcome: run `child` as a sub-actor, then continue this actor at phase `then`."""
    child: BaseState
    then: StrEnum


Outcome = StrEnum | Call | None


@dataclass
class StepContext:
    api: "Client"
    clock: Clock
    # Extra wait after `busy_until`. Arrival and cooldown times come from the server's clock but are waited out on
    # ours, which was measured 0.5-1 s ahead; without a margin the next step can reach the server too early.
    wait_margin: timedelta = timedelta(seconds=1)


Step = Callable[[Any, StepContext], Awaitable[Outcome]]

_ACTORS: dict[str, type["Actor"]] = {}


class Actor(Generic[S]):
    """
    Subclass to define an actor:

        class NavigateTo(Actor[NavigateState]):
            State = NavigateState
            steps = {NavigatePhase.ORBIT: orbit, ...}   # must cover every phase

    Class attributes:
    - `priority`: API priority of requests made while this actor is the top-level actor.
    - `max_failures`: consecutive failures of one step before the actor is marked FAILED.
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
        phases = set(state_type.phase_type())
        missing = phases - set(cls.steps)
        extra = set(cls.steps) - phases
        if missing or extra:
            raise TypeError(f"{cls.__name__}.steps must cover exactly the phases of {state_type.__name__}; "
                            f"missing {sorted(missing)}, unknown {sorted(extra)}")
        _ACTORS[kind] = cls


def actor_for(state: BaseState) -> type[Actor]:
    try:
        return _ACTORS[state.kind]
    except KeyError:
        raise LookupError(f"no actor registered for state kind {state.kind!r}") from None


def backoff_seconds(failures: int) -> float:
    return min(60.0, 2.0 ** failures)


class _WaitingListener:
    """Mirrors the API request an actor is queued on into its live state (for status display)."""

    def __init__(self) -> None:
        self.node: BaseState | None = None

    def on_queued(self, description: str) -> None:
        if self.node is not None:
            self.node.waiting_for = description

    def on_finished(self) -> None:
        if self.node is not None:
            self.node.waiting_for = None


class ActorRunner:
    """Drives one top-level actor (and the sub-actors it calls) until it is DONE or FAILED."""

    def __init__(self, state: BaseState, ctx: StepContext, store: "StateStore", resumed: bool = False):
        self.state = state  # live, committed state; replaced after every step
        self._ctx = ctx
        self._store = store
        self._needs_reconcile = resumed

    async def run(self) -> BaseState:
        request_priority.set(actor_for(self.state).priority)
        listener = _WaitingListener()
        request_listener.set(listener)
        while not self.state.finished:
            leaf = self.state.active_path()[-1]
            if leaf.busy_until is not None:
                await sleep_until(self._ctx.clock, leaf.busy_until + self._ctx.wait_margin)
            listener.node = leaf
            await self._step()
            self._store.save(self.state)
        return self.state

    async def _step(self) -> None:
        work = self.state.model_copy(deep=True)
        path = work.active_path()
        node = path[-1]
        actor = actor_for(node)
        node.busy_until = None
        try:
            if self._needs_reconcile:
                await actor.reconcile(node, self._ctx)  # may change the phase, or even finish the node
                self._needs_reconcile = False
                _hand_back(path)
                self.state = work
                return
            consuming_sub = node.sub is not None  # resuming after a finished Call
            outcome = await actor.steps[node.phase](node, self._ctx)
        except ChildFailed as error:
            self._fail(permanent=True, error=error)
            return
        except Exception as error:  # noqa: BLE001 - other step errors are retried after reconciling
            self._fail(permanent=actor.is_permanent(error), error=error)
            return

        if consuming_sub:
            node.sub = None
            node.resume = None
        node.failures = 0
        node.last_error = None
        if isinstance(outcome, Call):
            node.sub = outcome.child
            node.resume = outcome.then.value
        elif outcome is None:
            node.status = Status.DONE
        else:
            node.phase = outcome
        _hand_back(path)
        self.state = work

    def _fail(self, permanent: bool, error: Exception) -> None:
        """Record a failed step on the live state (the work copy is discarded)."""
        path = self.state.active_path()
        node = path[-1]
        node.failures += 1
        node.last_error = f"{type(error).__name__}: {error}"
        log.warning("actor %s (%s) step %s failed (%d): %s", self.state.actor_id, node.kind, node.phase,
                    node.failures, node.last_error)
        if permanent or node.failures >= actor_for(node).max_failures:
            node.status = Status.FAILED
            _hand_back(path)
        else:
            node.busy_until = self._ctx.clock.now() + timedelta(seconds=backoff_seconds(node.failures))
            self._needs_reconcile = True


def _hand_back(path: list[BaseState]) -> None:
    """If the deepest node just finished and was called by a parent, the parent continues at its resume phase."""
    node = path[-1]
    if node.finished and len(path) > 1:
        parent = path[-2]
        parent.phase = parent.phase_type()(parent.resume)
