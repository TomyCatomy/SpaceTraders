"""
Actors are state machines: a state class plus a table of step functions, one per phase.

A step takes the state and a context, does one thing (normally one API call), and returns what happens next:
- a phase: continue there;
- `Call(child_state, then=phase)`: run a sub-actor to completion, then continue at `then`;
- `Spawn([child_state, ...], then=phase)`: start the children as separate top-level actors running in parallel,
  wait for all of them, then continue at `then` (where `finished_children()` returns their final states);
- `Spawn([...], then=phase, wait="any")`: the same, but continue at `then` as soon as any child has finished (or
  `busy_until` has passed, or, if the step set `awaiting_nudge`, a `Supervisor.nudge` arrived), with
  `newly_finished_children()` giving the ones that finished (maybe none); the others keep running.
  That step may return another `Spawn` (its children join the running ones), a phase (wait again, then run it), or
  a `Call`; it may not finish the node while children still run;
- `None`: this actor is done.

The runner, not the actor, owns the loop. Each step runs on a deep copy of the state and is committed (and saved)
only if it returns normally, so a step that fails half way leaves no partial changes. Locals of a step die when it
returns, so everything that must survive lives on the state by construction.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Awaitable, Callable, ClassVar, Generic, Literal, TypeVar

from client.errors import error_code, is_permanent_error
from client.scheduler import Priority, request_listener, request_priority
from runtime.clock import Clock, sleep_until
from runtime.leases import LeaseConflict
from runtime.state import BaseState, ChildFailed, Status, running_children

if TYPE_CHECKING:
    from client.client import Client
    from runtime.fetch_cache import FetchCache
    from runtime.store import StateStore
    from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)

S = TypeVar("S", bound=BaseState)


@dataclass
class Call:
    """Step outcome: run `child` as a sub-actor, then continue this actor at phase `then`."""
    child: BaseState
    then: StrEnum


@dataclass
class Spawn:
    """
    Step outcome: run `children` as parallel top-level actors. `wait="all"`: continue at `then` when all have
    finished. `wait="any"`: continue at `then` whenever any child (these or ones still running from earlier spawns)
    has finished, or `busy_until` has passed.
    """
    children: list[BaseState]
    then: StrEnum
    wait: Literal["all", "any"] = "all"


Outcome = StrEnum | Call | Spawn | None


@dataclass
class StepContext:
    api: "Client"
    clock: Clock
    supervisor: "Supervisor | None" = None  # set by the Supervisor; needed for Spawn
    cache: "FetchCache | None" = None  # consulted and filled by the fetch actors (actors/fetch.py); None: no cache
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


Change = Callable[[BaseState], None]


class ActorRunner:
    """
    Drives one top-level actor (and the sub-actors it calls) until it is DONE, FAILED or CANCELLED.

    Control from outside (pause, resume, cancel, policy changes; see `Supervisor.update`) arrives as changes to the
    committed state, queued with `submit()` and applied only between steps: never while a step is in flight. Waits
    between steps (`busy_until`, spawned children, a pause, `awaiting_nudge`) are interrupted so that a change takes
    effect at once; the step in flight, if any, always finishes first.
    """

    def __init__(self, state: BaseState, ctx: StepContext, store: "StateStore", resumed: bool = False):
        self.state = state  # live, committed state; replaced after every step
        self._ctx = ctx
        self._store = store
        self._needs_reconcile = resumed
        self._changes: list[tuple[Change, asyncio.Future]] = []
        self._wake = asyncio.Event()  # set by submit() and nudge(): interrupts the wait between steps
        self._nudged = False
        self.parked = False  # waiting for a nudge (`awaiting_nudge`), with nothing else to do

    def submit(self, change: Change) -> asyncio.Future:
        """Queue a change to the committed state, applied (and saved) before the next step. Resolves to the state."""
        future = asyncio.get_running_loop().create_future()
        self._changes.append((change, future))
        self._wake.set()
        return future

    def nudge(self) -> None:
        """End an `awaiting_nudge` wait (now, or right after the step in flight)."""
        self._nudged = True
        self.parked = False
        self._wake.set()

    def take_changes(self) -> list[tuple[Change, asyncio.Future]]:
        """Queued changes not applied yet (handed to a replacement runner, or failed when the actor stops)."""
        changes, self._changes = self._changes, []
        return changes

    async def run(self) -> BaseState:
        request_priority.set(actor_for(self.state).priority)
        listener = _WaitingListener()
        request_listener.set(listener)
        while True:
            self._apply_changes()
            if self.state.finished:
                return self.state
            if self.state.paused:
                self.state.waiting_for = "paused"
                await self._wake.wait()
                self.state.waiting_for = None
                continue
            leaf = self.state.active_path()[-1]
            # A wait-any node with running children waits for one of them or for `busy_until`, whichever is first.
            watching = (leaf.wait_any and bool(leaf.children) and leaf.sub is None and not self._needs_reconcile
                        and self._ctx.supervisor is not None)
            if watching and leaf.awaiting_nudge and self._nudged:
                pass  # a wait-any node that also awaits a nudge was nudged: look now
            elif watching:
                listener.node = leaf
                leaf.waiting_for = f"any of {len(leaf.children)} spawned actor(s)"
                done = await self._interruptible(self._watch(leaf))
                leaf.waiting_for = None
                if not done:
                    continue
            elif leaf.awaiting_nudge and (self._needs_reconcile or self._nudged):
                pass  # nudged (perhaps while its last step was in flight), or reloaded (a nudge may be lost): look now
            elif leaf.awaiting_nudge:
                self.parked = True
                woke = await self._interruptible(self._park(leaf))
                self.parked = False
                if not woke:
                    continue
            elif leaf.busy_until is not None:
                if not await self._interruptible(sleep_until(self._ctx.clock, leaf.busy_until + self._ctx.wait_margin)):
                    continue
            self._nudged = False
            listener.node = leaf
            if (leaf.children and not leaf.wait_any and not self._needs_reconcile
                    and self._ctx.supervisor is not None):
                leaf.waiting_for = f"{len(leaf.children)} spawned actor(s)"
                done = await self._interruptible(self._ctx.supervisor.wait_all(leaf.children))
                leaf.waiting_for = None
                if not done:
                    continue
            await self._step()
            self._store.save(self.state)
            self._committed()

    def _apply_changes(self) -> None:
        self._wake.clear()
        if not self._changes:
            return
        changes, self._changes = self._changes, []
        was_paused = self.state.paused
        work = self.state.model_copy(deep=True)
        applied = []
        for change, future in changes:
            try:
                change(work)
            except Exception as error:  # noqa: BLE001 - reported to whoever submitted the change
                if not future.done():
                    future.set_exception(error)
                continue
            applied.append(future)
        previous, self.state = self.state, work
        if was_paused and not work.paused:
            self._needs_reconcile = True  # the world may have changed while paused
        self._store.save(work)
        if work.finished:
            self.state.waiting_for = None
        self._committed(previous)
        for future in applied:
            if not future.done():
                future.set_result(work)

    async def _watch(self, leaf: BaseState) -> None:
        """Until any of the leaf's children has finished, or its `busy_until` (plus the margin) has passed."""
        waits = [asyncio.ensure_future(self._ctx.supervisor.wait_any(leaf.children))]
        if leaf.busy_until is not None:
            waits.append(asyncio.ensure_future(
                sleep_until(self._ctx.clock, leaf.busy_until + self._ctx.wait_margin)))
        try:
            done, _ = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waits:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*waits, return_exceptions=True)
        for task in done:
            task.result()  # re-raise what it raised (e.g. a fatal error seen by wait_any)

    def _committed(self, previous: BaseState | None = None) -> None:
        """Tell the supervisor (its event bus) about the state just saved; `previous` for a control change."""
        if self._ctx.supervisor is not None:
            self._ctx.supervisor.committed(self.state, previous)

    async def _park(self, leaf: BaseState) -> None:
        if leaf.busy_until is not None:
            await sleep_until(self._ctx.clock, leaf.busy_until)
        else:
            await asyncio.get_running_loop().create_future()  # until interrupted

    async def _interruptible(self, awaitable: Awaitable[Any]) -> bool:
        """Await, unless a change or nudge arrives first. True if it completed; its exceptions propagate."""
        if self._wake.is_set():
            if asyncio.iscoroutine(awaitable):
                awaitable.close()
            return False
        work = asyncio.ensure_future(awaitable)
        wake = asyncio.ensure_future(self._wake.wait())
        try:
            await asyncio.wait({work, wake}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (work, wake):
                if not task.done():
                    task.cancel()
            await asyncio.gather(work, wake, return_exceptions=True)
        if work.cancelled():
            return False
        work.result()  # re-raise what it raised (e.g. a fatal error seen by wait_all)
        return True

    async def _step(self) -> None:
        work = self.state.model_copy(deep=True)
        path = work.active_path()
        node = path[-1]
        actor = actor_for(node)
        node.busy_until = None
        node.awaiting_nudge = False
        try:
            if self._needs_reconcile:
                await actor.reconcile(node, self._ctx)  # may change the phase, or even finish the node
                self._needs_reconcile = False
                _hand_back(path)
                self.state = work
                return
            consuming_sub = node.sub is not None  # resuming after a finished Call
            consuming_children = bool(node.children)  # resuming after a Spawn
            if consuming_children:
                if self._ctx.supervisor is None:
                    raise SpawnError("this actor spawned children, which needs a Supervisor")
                if node.wait_any:  # whichever have finished by now (the runner waited for at least one, or a timer)
                    node.spawned = self._ctx.supervisor.finished(node.children)
                else:
                    node.spawned = await self._ctx.supervisor.wait_all(node.children)
            still_running = running_children(node)  # taken before the step, which may touch `spawned`
            outcome = await actor.steps[node.phase](node, self._ctx)
            if isinstance(outcome, Spawn):
                _check_spawn(outcome, self._ctx)
            if still_running and outcome is None:
                raise SpawnError(f"cannot finish while {len(still_running)} spawned actor(s) still run")
        except (ChildFailed, SpawnError, LeaseConflict) as error:
            self._fail(permanent=True, error=error)
            return
        except Exception as error:  # noqa: BLE001 - other step errors are retried after reconciling
            self._fail(permanent=actor.is_permanent(error), error=error)
            return

        if consuming_sub:
            node.sub = None
            node.resume = None
        if consuming_children:
            node.children = still_running  # always empty after a wait for all
            node.spawned = []
        node.failures = 0
        node.last_error = None
        node.error_code = None
        if isinstance(outcome, Call):
            node.sub = outcome.child
            node.resume = outcome.then.value
        elif isinstance(outcome, Spawn):
            for child in outcome.children:
                child.parent_id = work.actor_id
            node.children = [*node.children, *(child.actor_id for child in outcome.children)]
            node.wait_any = outcome.wait == "any"
            node.phase = outcome.then
        elif outcome is None:
            node.status = Status.DONE
        else:
            node.phase = outcome
        node.wait_any = node.wait_any and bool(node.children)
        _hand_back(path)
        supervisor = self._ctx.supervisor
        if supervisor is not None:
            try:
                # Lease what the tree now needs (e.g. the ship of a sub-actor just called) before any request
                # uses it; on conflict the step is discarded.
                supervisor.update_claims(work)
                if isinstance(outcome, Spawn):
                    supervisor.lease_children(outcome.children, parent_id=work.actor_id)
            except LeaseConflict as error:
                supervisor.update_claims(self.state)  # back to what the committed state holds
                self._fail(permanent=True, error=error)
                return
        self.state = work
        if isinstance(outcome, Spawn):
            # Parent and children are saved in one transaction: a crash can never leave children without the
            # parent knowing about them (or the reverse), so a resumed parent never spawns duplicates.
            supervisor.spawn(outcome.children, parent=work)

    def _fail(self, permanent: bool, error: Exception) -> None:
        """Record a failed step on the live state (the work copy is discarded)."""
        path = self.state.active_path()
        node = path[-1]
        node.failures += 1
        node.error_code = error_code(error)
        code = f" (error code {node.error_code})" if node.error_code is not None else ""
        node.last_error = f"{type(error).__name__}{code}: {error}"
        log.warning("actor %s (%s) step %s failed (%d): %s", self.state.actor_id, node.kind, node.phase,
                    node.failures, node.last_error)
        if permanent or node.failures >= actor_for(node).max_failures:
            node.status = Status.FAILED
            node.failed_permanently = permanent
            _hand_back(path)
        else:
            node.busy_until = self._ctx.clock.now() + timedelta(seconds=backoff_seconds(node.failures))
            node.awaiting_nudge = False  # the backoff is a plain timer: a nudge or a reload does not cut it short
            self._needs_reconcile = True


class SpawnError(Exception):
    """A Spawn that can never work (no supervisor, or a child kind without an actor). Fails the node at once."""


def _check_spawn(spawn: Spawn, ctx: StepContext) -> None:
    if ctx.supervisor is None:
        raise SpawnError("Spawn needs a Supervisor (StepContext.supervisor is not set)")
    if spawn.wait not in ("all", "any"):
        raise SpawnError(f"Spawn.wait must be 'all' or 'any', not {spawn.wait!r}")
    if not spawn.children:
        raise SpawnError("Spawn needs at least one child")
    for child in spawn.children:
        if child.kind not in _ACTORS:
            raise SpawnError(f"no actor registered for spawned state kind {child.kind!r}")


def _hand_back(path: list[BaseState]) -> None:
    """If the deepest node just finished and was called by a parent, the parent continues at its resume phase."""
    node = path[-1]
    if node.finished and len(path) > 1:
        parent = path[-2]
        parent.phase = parent.phase_type()(parent.resume)
