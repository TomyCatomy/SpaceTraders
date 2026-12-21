"""The runner's base layer: queued changes, nudges, and the waits between steps."""
import asyncio
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from runtime.actor.context import StepContext
from runtime.clock import sleep_until
from runtime.state import BaseState
from runtime.state.copying import copy_state

if TYPE_CHECKING:
    from runtime.store import StateStore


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


class _RunnerBase:
    """
    The runner's state, the changes queued from outside, and the waits between steps that a change or a
    nudge interrupts.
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

    def _apply_changes(self) -> None:
        self._wake.clear()
        if not self._changes:
            return
        changes, self._changes = self._changes, []
        previous, work = self.state, copy_state(self.state)
        applied = _apply_each(changes, work)
        self._commit_change(previous, work)
        for future in applied:
            if not future.done():
                future.set_result(work)

    def _commit_change(self, previous: BaseState, work: BaseState) -> None:
        """Make the changed state the committed one, save it and report it."""
        self.state = work
        if previous.paused and not work.paused:
            self._needs_reconcile = True  # the world may have changed while paused
        self._store.save(work)
        if work.finished:
            work.waiting_for = None
        self._committed(previous)

    async def _watch(self, leaf: BaseState) -> None:
        """Until any of the leaf's children has finished, or its `busy_until` (plus the margin) has passed."""
        waits = [self._ctx.supervisor.wait_any(leaf.children)]
        if leaf.busy_until is not None:
            waits.append(sleep_until(self._ctx.clock, leaf.busy_until + self._ctx.wait_margin))
        for task in await first_completed(*waits):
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
        await first_completed(work, self._wake.wait())
        if work.cancelled():
            return False
        work.result()  # re-raise what it raised (e.g. a fatal error seen by wait_all)
        return True


def _apply_each(changes: list[tuple[Change, asyncio.Future]], work: BaseState) -> list[asyncio.Future]:
    """Apply each change to `work`. A change that raises fails its own future only; returns the others'."""
    applied = []
    for change, future in changes:
        try:
            change(work)
        except Exception as error:  # noqa: BLE001 - reported to whoever submitted the change
            if not future.done():
                future.set_exception(error)
            continue
        applied.append(future)
    return applied


async def first_completed(*awaitables: Awaitable[Any]) -> set[asyncio.Future]:
    """Run the awaitables until one completes, then cancel the others and wait for them. Returns the done ones."""
    tasks = [asyncio.ensure_future(a) for a in awaitables]
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return done
