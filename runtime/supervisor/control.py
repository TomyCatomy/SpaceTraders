"""The Supervisor: control of running actors (get, update, pause, resume, cancel, nudge, listeners)."""
import asyncio
from typing import Callable

from runtime.actor import Change
from runtime.events import EventType
from runtime.state import BaseState, cancel_tree
from runtime.supervisor.waiting import _SupervisorWaiting


class Supervisor(_SupervisorWaiting):
    """
    Usage:

        async with ApiScheduler() as scheduler, Supervisor(StepContext(api, clock), store) as supervisor:
            supervisor.resume_all()
            supervisor.add(NavigateState(ship="SHIP-1", dest="X1-A1-B2"))
            ...

    Leaving the `async with` cancels every actor. Nothing is saved on the way out: the store already holds each
    actor's last completed step, which is exactly where it should resume.

    Spawned actors are ordinary top-level actors with a `parent_id`: they have their own row and task, resume on
    their own after a restart, and stay in the store when finished (their parent reads their final state from it).

    The supervisor also holds the resource leases (runtime/leases.py): no two unrelated running actors may claim the
    same ship.

    Control (`pause`, `resume`, `cancel`, and the general `update`) changes an actor's committed state between two of
    its steps and saves it, so its effect survives a restart. All three act on the actor and, recursively, on the
    actors it spawned. `remove()` is different: it kills the tasks and deletes the rows (no history).

    `events` (runtime/events.py) publishes what happens to the actors: started, every committed step, control
    changes, finished. Publishing never blocks or fails an actor.
    """

    def get(self, actor_id: str) -> BaseState | None:
        """The live state of a running top-level actor, else its stored state (finished ones too), else None."""
        runner = self._runners.get(actor_id)
        return runner.state if runner is not None else self._store.get(actor_id)

    def running(self) -> list[BaseState]:
        """Live states of the running top-level actors (spawned ones included)."""
        return [runner.state for runner in list(self._runners.values())]

    def is_running(self, actor_id: str) -> bool:
        return actor_id in self._tasks

    def is_parked(self, actor_id: str) -> bool:
        """Whether the actor is idle until nudged (`awaiting_nudge`), with no change or nudge pending."""
        runner = self._runners.get(actor_id)
        return runner is not None and runner.parked

    async def update(self, actor_id: str, change: Change) -> BaseState:
        """
        Apply `change` to a top-level actor's committed state between two steps, save it, and return the new state.

        A running actor applies it right after the step in flight (at once if it is waiting: on `busy_until`,
        children, a pause or a nudge). A stored actor without a task (finished, or not resumed yet) is changed in
        the store directly. `change` must be quick, synchronous and a no-op where it does not apply (e.g. on a
        finished state). Raises KeyError for an unknown actor.
        """
        return await self.post(actor_id, change)

    def post(self, actor_id: str, change: Change) -> asyncio.Future:
        """`update` without waiting for the step in flight: the change is queued (or made in the store at once) and
        the future resolves to the state once it is committed; it fails if the actor is stopped before that."""
        runner = self._runners.get(actor_id)
        task = self._tasks.get(actor_id)
        if runner is not None and task is not None and not task.done():
            return runner.submit(change)
        state = self._stored(actor_id)
        if not state.finished:
            self._change_stored(state, change)
        done = asyncio.get_running_loop().create_future()
        done.set_result(state)
        return done

    def _change_stored(self, state: BaseState, change: Change) -> None:
        """Change an actor that has no task, in the store."""
        previous = state.model_copy()
        change(state)
        self._store.save(state)
        self.committed(state, previous)
        if state.finished:
            self.leases.release(state.actor_id)
            self.emit(EventType.FINISHED, state)

    async def pause(self, actor_id: str) -> list[BaseState]:
        """
        Pause an actor and the unfinished actors it spawned (recursively): each finishes the step in flight, then
        runs no further step until resumed. They stay RUNNING with their leases, and stay paused across a restart.
        Returns when every one of them has stopped. Raises KeyError for an unknown actor.
        """
        return await self._for_tree(actor_id, _pause)

    async def resume(self, actor_id: str) -> list[BaseState]:
        """Undo `pause` for an actor and the actors it spawned; each reconciles before its next step."""
        return await self._for_tree(actor_id, _resume)

    async def cancel(self, actor_id: str) -> list[BaseState]:
        """
        Cancel an actor and the actors it spawned (recursively), each after the step in flight: every unfinished
        node of its tree becomes CANCELLED, its leases are released and its row is kept as history. Nothing is
        undone in the game (a ship in transit keeps flying and arrives; it is simply no longer commanded).
        A parent is cancelled before its children, so it never sees them end and continues.
        """
        return await self._for_tree(actor_id, cancel_tree, until_stopped=True)

    async def _for_tree(self, actor_id: str, change: Change, until_stopped: bool = False) -> list[BaseState]:
        top = await self.update(actor_id, change)
        task = self._tasks.get(actor_id)
        if until_stopped and task is not None:
            await asyncio.wait({task})  # its task ends right after the change; leases are released then
        children = self._store.children_of(actor_id)
        below = await asyncio.gather(*(self._for_tree(child, change, until_stopped) for child in children))
        return [top, *(state for states in below for state in states)]

    def nudge(self, actor_id: str) -> None:
        """Wake an actor waiting with `awaiting_nudge` (no-op for an actor that is not running)."""
        runner = self._runners.get(actor_id)
        if runner is not None:
            runner.nudge()

    def add_finish_listener(self, listener: Callable[[BaseState], None]) -> None:
        """Call `listener(final_state)` whenever a top-level actor finishes (DONE, FAILED or CANCELLED)."""
        self._finish_listeners.append(listener)

    def remove_finish_listener(self, listener: Callable[[BaseState], None]) -> None:
        """Undo `add_finish_listener` (no-op if it is not registered)."""
        if listener in self._finish_listeners:
            self._finish_listeners.remove(listener)


def _pause(state: BaseState) -> None:
    if not state.finished:
        state.paused = True


def _resume(state: BaseState) -> None:
    state.paused = False
