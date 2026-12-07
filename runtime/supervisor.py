"""Owns the running actors: starts them, resumes them after a restart, spawns children, and reports on them."""
import asyncio
import dataclasses
import logging
from typing import Any, Callable

from runtime.actor import ActorRunner, Change, StepContext
from runtime.events import EventBus, EventType, RuntimeEvent
from runtime.leases import LeaseConflict, LeaseTable
from runtime.state import BaseState, Status, cancel_tree
from runtime.store import StateStore

log = logging.getLogger(__name__)


class Supervisor:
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

    def __init__(self, ctx: StepContext, store: StateStore, max_restarts: int = 3, restart_delay: float = 5.0,
                 events: EventBus | None = None):
        self._ctx = dataclasses.replace(ctx, supervisor=self)
        self._store = store
        self._max_restarts = max_restarts
        self._restart_delay = restart_delay
        self._runners: dict[str, ActorRunner] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._fatal: asyncio.Future | None = None
        self._stopping = False  # set by stop(): no actor is started any more
        self._finish_listeners: list[Callable[[BaseState], None]] = []
        self.leases = LeaseTable()
        self.events = events or EventBus(clock=ctx.clock)

    @property
    def store(self) -> StateStore:
        return self._store

    @property
    def ctx(self) -> StepContext:
        return self._ctx

    async def __aenter__(self) -> "Supervisor":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stop()

    def add(self, state: BaseState) -> None:
        """Start a new top-level actor. Raises LeaseConflict if it claims a ship another actor holds."""
        if state.actor_id in self._tasks:
            raise ValueError(f"actor {state.actor_id} is already running")
        self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())
        self._store.save(state)
        self._start(state, resumed=False)

    def update_claims(self, state: BaseState) -> None:
        """Re-lease what a top-level actor's tree claims now. Raises LeaseConflict and changes nothing on conflict."""
        self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())

    def lease_children(self, children: list[BaseState], parent_id: str) -> None:
        """Lease new children all or nothing (siblings may not share a ship). Call before `spawn()`."""
        self.leases.lease_many([(c.actor_id, parent_id, c.tree_claims()) for c in children])

    def spawn(self, children: list[BaseState], parent: BaseState) -> None:
        """Save `parent` and its new, already leased `children` in one transaction, then start the children."""
        self._store.save_many([parent, *children])
        for child in children:
            self._start(child, resumed=False)

    def resume_all(self) -> int:
        """
        Start every stored actor that has not finished. Returns how many were resumed.

        Leases are rebuilt from the stored states. They cannot conflict unless the database was edited by hand;
        an actor that does conflict is marked FAILED instead of being started.
        """
        states = [s for s in self._store.load(Status.RUNNING) if s.actor_id not in self._tasks]
        parents = {s.actor_id: s.parent_id for s in states}

        def depth(state: BaseState) -> int:  # ancestors first: a lease lent to a descendant needs its lineage known
            n, parent = 0, state.parent_id
            while parent in parents and n < len(parents):
                n, parent = n + 1, parents[parent]
            return n
        states.sort(key=depth)
        started = 0
        for state in states:
            try:
                self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())
            except LeaseConflict as error:
                log.error("not resuming actor %s: %s", state.actor_id, error)
                state.status = Status.FAILED
                state.last_error = f"LeaseConflict on resume: {error}"
                self._store.save(state)
                continue
            self._start(state, resumed=True)
            started += 1
        return started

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
        while True:
            fatal = self._fatal_future()
            done, _ = await asyncio.wait(pending | {fatal}, return_when=asyncio.FIRST_COMPLETED)
            if fatal.done():
                raise fatal.exception()
            if done:
                return

    def finished(self, actor_ids: list[str]) -> list[BaseState]:
        """
        The stored final states of those of the actors that have finished, in the given order. An actor counts only
        once its task has ended, and its leases are released by then, so its ship can be given to a new actor at once.
        """
        states = []
        for actor_id in actor_ids:
            task = self._tasks.get(actor_id)
            if task is not None and not task.done():
                continue
            state = self._store.get(actor_id)
            if state is None:
                raise KeyError(actor_id)
            if state.finished:
                if task is not None:
                    self.leases.release(actor_id)  # the task's done callback (`_forget`) may not have run yet
                states.append(state)
        return states

    def _ensure_running(self, actor_ids: list[str]) -> None:
        """Start each stored, unfinished actor among `actor_ids` that has no task (e.g. a child of a resumed parent).
        Not while stopping: a child whose task was just cancelled has no task either."""
        if self._stopping:
            return
        for actor_id in actor_ids:
            if actor_id not in self._tasks:
                state = self._store.get(actor_id)
                if state is None:
                    raise KeyError(actor_id)
                if not state.finished:
                    self.leases.lease(state.actor_id, state.parent_id, state.tree_claims())
                    self._start(state, resumed=True)

    # --- control -------------------------------------------------------------------------------------------------

    def get(self, actor_id: str) -> BaseState | None:
        """The live state of a running top-level actor, else its stored state (finished ones too), else None."""
        runner = self._runners.get(actor_id)
        return runner.state if runner is not None else self._store.get(actor_id)

    def running(self) -> list[BaseState]:
        """Live states of the running top-level actors (spawned ones included)."""
        return [runner.state for runner in self._runners.values()]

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
        runner = self._runners.get(actor_id)
        task = self._tasks.get(actor_id)
        if runner is not None and task is not None and not task.done():
            return await runner.submit(change)
        state = self._store.get(actor_id)
        if state is None:
            raise KeyError(actor_id)
        if not state.finished:
            previous = state.model_copy()
            change(state)
            self._store.save(state)
            self.committed(state, previous)
            if state.finished:
                self.leases.release(actor_id)
                self.emit(EventType.FINISHED, state)
        return state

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

    # --- events --------------------------------------------------------------------------------------------------

    def emit(self, type: EventType, state: BaseState, **fields: Any) -> None:
        """Publish an event about a top-level actor (`RuntimeEvent.for_actor`). Never raises."""
        try:
            bus = self.events
            bus.publish(RuntimeEvent.for_actor(type, state, bus.now(), include_state=bus.wants_state, **fields))
        except Exception:  # noqa: BLE001 - observers must never break an actor
            log.exception("could not publish %s for actor %s", type, state.actor_id)

    def committed(self, state: BaseState, previous: BaseState | None = None) -> None:
        """Called by the runner right after it saved a committed state: after a step (`previous` None) or after a
        control change (`previous`: the state before it). Publishes the matching event."""
        if previous is None:
            self.emit(EventType.STEP, state)
        elif state.finished and not previous.finished:
            self.emit(EventType.CANCELLED, state)
        elif state.paused != previous.paused:
            self.emit(EventType.PAUSED if state.paused else EventType.RESUMED, state)
        else:
            self.emit(EventType.UPDATED, state)

    async def remove(self, actor_id: str) -> None:
        """Kill an actor and every actor it spawned (recursively) and delete their rows. Prefer `cancel()`."""
        # The actor first, then its children: a parent still running while a child is being stopped could restart
        # that child (`wait_all` starts a stored, unfinished child that has no task) and lease its ship again.
        task = self._tasks.pop(actor_id, None)
        self._runners.pop(actor_id, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        for child_id in self._store.children_of(actor_id):
            await self.remove(child_id)
        self.leases.release(actor_id)
        self._store.delete(actor_id)

    async def stop(self) -> None:
        self._stopping = True
        while self._tasks:  # until none is left, should one start meanwhile
            tasks = list(self._tasks.values())
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for actor_id in [a for a, t in self._tasks.items() if t.done()]:
                del self._tasks[actor_id]
        self._stopping = False
        self._tasks.clear()
        self._runners.clear()
        self.leases = LeaseTable()
        if self._fatal is not None and self._fatal.done():
            self._fatal.exception()  # mark retrieved; whoever needed it has already seen it

    def snapshot(self) -> list[dict[str, Any]]:
        """Live state of every running actor, JSON-ready (includes `waiting_for`)."""
        return [runner.state.model_dump(mode="json") for runner in self._runners.values()]

    def _fatal_future(self) -> asyncio.Future:
        if self._fatal is None:
            self._fatal = asyncio.get_running_loop().create_future()
        return self._fatal

    def _start(self, state: BaseState, resumed: bool) -> None:
        runner = ActorRunner(state, self._ctx, self._store, resumed=resumed)
        self._runners[state.actor_id] = runner
        task = asyncio.create_task(self._supervise(runner), name=f"actor:{state.kind}:{state.actor_id}")
        self._tasks[state.actor_id] = task
        task.add_done_callback(lambda _t, actor_id=state.actor_id: self._forget(actor_id, _t))
        self.emit(EventType.STARTED, state, resumed=resumed)

    def _forget(self, actor_id: str, task: asyncio.Task) -> None:
        runner = self._runners.get(actor_id)
        if self._tasks.get(actor_id) is task:
            del self._tasks[actor_id]
            self._runners.pop(actor_id, None)
            self.leases.release(actor_id)
        if runner is not None:
            for _change, future in runner.take_changes():  # only left when the task was killed
                if not future.done():
                    future.set_exception(RuntimeError(f"actor {actor_id} stopped before the change was applied"))
        if task.cancelled():
            return
        error = task.exception()
        if error is not None:  # only BaseExceptions get here; _supervise handles Exceptions
            fatal = self._fatal_future()
            if not fatal.done():
                fatal.set_exception(error)
            return
        if runner is not None and runner.state.finished:
            self.emit(EventType.FINISHED, runner.state)
            for listener in list(self._finish_listeners):
                try:
                    listener(runner.state)
                except Exception:  # noqa: BLE001 - a listener's bug must not break the supervisor
                    log.exception("finish listener failed for actor %s", actor_id)

    async def _supervise(self, runner: ActorRunner) -> None:
        """Run an actor; if the runner itself breaks (a bug, a database error), restart it from its last save."""
        restarts = 0
        while True:
            try:
                await runner.run()
                return
            except Exception:  # step errors are handled inside the runner; this is infrastructure failing
                actor_id = runner.state.actor_id
                restarts += 1
                log.exception("actor %s crashed (restart %d/%d)", actor_id, restarts, self._max_restarts)
                if restarts > self._max_restarts:
                    runner.state.status = Status.FAILED
                    runner.state.last_error = "runner crashed repeatedly; see logs"
                    self._store.save(runner.state)
                    return
                await self._ctx.clock.sleep(self._restart_delay)
                saved = self._store.get(actor_id) or runner.state
                old, runner = runner, ActorRunner(saved, self._ctx, self._store, resumed=True)
                for change, future in old.take_changes():
                    runner.submit(change).add_done_callback(lambda f, future=future: _relay(f, future))
                self._runners[actor_id] = runner
                self.emit(EventType.STARTED, saved, resumed=True, detail={"restarts": restarts})


def _pause(state: BaseState) -> None:
    if not state.finished:
        state.paused = True


def _resume(state: BaseState) -> None:
    state.paused = False


def _relay(source: asyncio.Future, target: asyncio.Future) -> None:
    if target.done():
        return
    if source.cancelled():
        target.cancel()
    elif source.exception() is not None:
        target.set_exception(source.exception())
    else:
        target.set_result(source.result())
