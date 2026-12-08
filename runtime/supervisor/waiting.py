"""Waiting for actors to finish."""
import asyncio

from runtime.state import BaseState
from runtime.supervisor.starting import _SupervisorStarting


class _SupervisorWaiting(_SupervisorStarting):
    """Waiting for actors to finish."""

    async def wait(self, actor_id: str) -> BaseState:
        """Wait for an actor to finish and return its final state."""
        return (await self.wait_all([actor_id]))[0]

    async def wait_all(self, actor_ids: list[str]) -> list[BaseState]:
        """
        Wait for all the actors to finish; return their final states in the same order. A stored actor that is
        still RUNNING but has no task (e.g. a child whose parent was resumed on its own) is started first.

        If any actor dies of a BaseException (the process is being killed), that exception is raised here too, so
        waiters do not hang on an actor that will never finish.
        """
        self._ensure_running(actor_ids)
        pending = {self._tasks[a] for a in actor_ids if a in self._tasks}
        while pending:
            fatal = self._fatal_future()
            done, pending = await asyncio.wait(pending | {fatal}, return_when=asyncio.FIRST_COMPLETED)
            if fatal.done():
                raise fatal.exception()
            pending.discard(fatal)
        states = [self._store.get(a) for a in actor_ids]
        return states  # type: ignore[return-value]  # each id was checked above or saved by its runner

    async def wait_any(self, actor_ids: list[str]) -> None:
        """
        Wait until at least one of the actors has finished (at once if one already has). Starts stored, unfinished
        actors without a task first, and raises a BaseException that killed an actor, like `wait_all`.
        """
        self._ensure_running(actor_ids)
        pending = {self._tasks[a] for a in actor_ids if a in self._tasks}
        if len(pending) < len(actor_ids):
            return  # one has no task: it is finished
        while not await self._first_done(pending):
            pass

    async def _first_done(self, pending: set[asyncio.Task]) -> bool:
        """Wait for the first of `pending` to end, or raise a fatal error. True if one ended."""
        fatal = self._fatal_future()
        done, _ = await asyncio.wait(pending | {fatal}, return_when=asyncio.FIRST_COMPLETED)
        if fatal.done():
            raise fatal.exception()
        return bool(done)

    def finished(self, actor_ids: list[str]) -> list[BaseState]:
        """
        The stored final states of those of the actors that have finished, in the given order. An actor counts only
        once its task has ended, and its leases are released by then, so its ship can be given to a new actor at once.
        """
        return [state for state in map(self._finished_state, actor_ids) if state is not None]

    def _finished_state(self, actor_id: str) -> BaseState | None:
        task = self._tasks.get(actor_id)
        if task is not None and not task.done():
            return None
        state = self._stored(actor_id)
        if not state.finished:
            return None
        if task is not None:
            self.leases.release(actor_id)  # the task's done callback (`_forget`) may not have run yet
        return state
