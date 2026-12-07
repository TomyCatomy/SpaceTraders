"""The runner's base layer: queued changes, nudges, and the waits between steps."""
import asyncio
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from runtime.clock import sleep_until
from runtime.state import BaseState

if TYPE_CHECKING:
    from runtime.store import StateStore
from runtime.actor.context import StepContext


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
