"""The supervisor's tasks: one per running actor."""
import asyncio

from runtime.actor import ActorRunner
from runtime.events import EventType
from runtime.leases import LeaseTable
from runtime.state import BaseState, Status
from runtime.supervisor.base import _SupervisorBase, log


class _SupervisorTasks(_SupervisorBase):
    """
    One asyncio task per running actor: started, restarted when its runner breaks, forgotten when
    it ends; and stopping or removing them.
    """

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
            self._drop_task(actor_id)
        if runner is not None:
            _fail_pending_changes(runner, actor_id)
        if not task.cancelled():
            self._ended(task, runner)

    def _ended(self, task: asyncio.Task, runner: ActorRunner | None) -> None:
        if task.exception() is not None:  # only BaseExceptions get here; _supervise handles Exceptions
            self._set_fatal(task.exception())
        elif runner is not None and runner.state.finished:
            self._announce_finished(runner.state)

    def _drop_task(self, actor_id: str) -> None:
        del self._tasks[actor_id]
        self._runners.pop(actor_id, None)
        self.leases.release(actor_id)

    def _set_fatal(self, error: BaseException) -> None:
        fatal = self._fatal_future()
        if not fatal.done():
            fatal.set_exception(error)

    def _announce_finished(self, state: BaseState) -> None:
        self.emit(EventType.FINISHED, state)
        for listener in list(self._finish_listeners):
            try:
                listener(state)
            except Exception:  # noqa: BLE001 - a listener's bug must not break the supervisor
                log.exception("finish listener failed for actor %s", state.actor_id)

    async def _supervise(self, runner: ActorRunner) -> None:
        """Run an actor; if the runner itself breaks (a bug, a database error), restart it from its last save."""
        restarts = 0
        while runner is not None:
            try:
                await runner.run()
                return
            except Exception:  # step errors are handled inside the runner; this is infrastructure failing
                restarts += 1
                runner = await self._restart(runner, restarts)

    async def _restart(self, runner: ActorRunner, restarts: int) -> ActorRunner | None:
        """After a crash: a new runner from the last save, after a delay; None (FAILED) after too many."""
        log.exception("actor %s crashed (restart %d/%d)", runner.state.actor_id, restarts, self._max_restarts)
        if restarts > self._max_restarts:
            return self._give_up(runner)
        await self._ctx.clock.sleep(self._restart_delay)
        return self._replacement(runner, restarts)

    def _give_up(self, runner: ActorRunner) -> None:
        runner.state.status = Status.FAILED
        runner.state.last_error = "runner crashed repeatedly; see logs"
        self._store.save(runner.state)

    def _replacement(self, old: ActorRunner, restarts: int) -> ActorRunner:
        saved = self._store.get(old.state.actor_id) or old.state
        runner = ActorRunner(saved, self._ctx, self._store, resumed=True)
        for change, future in old.take_changes():
            runner.submit(change).add_done_callback(lambda f, future=future: _relay(f, future))
        self._runners[saved.actor_id] = runner
        self.emit(EventType.STARTED, saved, resumed=True, detail={"restarts": restarts})
        return runner

    async def stop(self) -> None:
        self._stopping = True
        while self._tasks:  # until none is left, should one start meanwhile
            await self._cancel_tasks()
        self._stopping = False
        self._tasks.clear()
        self._runners.clear()
        self.leases = LeaseTable(clock=self._ctx.clock)
        if self._fatal is not None and self._fatal.done():
            self._fatal.exception()  # mark retrieved; whoever needed it has already seen it

    async def _cancel_tasks(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for actor_id in [a for a, t in self._tasks.items() if t.done()]:
            del self._tasks[actor_id]

    async def remove(self, actor_id: str) -> None:
        """Kill an actor and every actor it spawned (recursively) and delete their rows. Prefer `cancel()`."""
        # The actor first, then its children: a parent still running while a child is being stopped could restart
        # that child (`wait_all` starts a stored, unfinished child that has no task) and lease its ship again.
        task = self._tasks.pop(actor_id, None)
        runner = self._runners.pop(actor_id, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if runner is not None:
            _fail_pending_changes(runner, actor_id)  # `_forget` no longer finds the runner
        for child_id in self._store.children_of(actor_id):
            await self.remove(child_id)
        self.leases.release(actor_id)
        self._store.delete(actor_id)


def _fail_pending_changes(runner: ActorRunner, actor_id: str) -> None:
    """Changes still queued are only left when the task was killed: fail them."""
    for _change, future in runner.take_changes():
        if not future.done():
            future.set_exception(RuntimeError(f"actor {actor_id} stopped before the change was applied"))


def _relay(source: asyncio.Future, target: asyncio.Future) -> None:
    if target.done():
        return
    if source.cancelled():
        target.cancel()
    elif source.exception() is not None:
        target.set_exception(source.exception())
    else:
        target.set_result(source.result())
