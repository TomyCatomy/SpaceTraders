"""Owns the running actors: starts them, resumes them after a restart, and reports on them."""
import asyncio
import logging
from typing import Any

from runtime.actor import ActorRunner, StepContext
from runtime.state import BaseState, Status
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
    """

    def __init__(self, ctx: StepContext, store: StateStore, max_restarts: int = 3, restart_delay: float = 5.0):
        self._ctx = ctx
        self._store = store
        self._max_restarts = max_restarts
        self._restart_delay = restart_delay
        self._runners: dict[str, ActorRunner] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    async def __aenter__(self) -> "Supervisor":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stop()

    def add(self, state: BaseState) -> None:
        """Start a new top-level actor."""
        if state.actor_id in self._tasks:
            raise ValueError(f"actor {state.actor_id} is already running")
        self._store.save(state)
        self._start(state, resumed=False)

    def resume_all(self) -> int:
        """Start every stored actor that has not finished. Returns how many were resumed."""
        states = [s for s in self._store.load(Status.RUNNING) if s.actor_id not in self._tasks]
        for state in states:
            self._start(state, resumed=True)
        return len(states)

    async def wait(self, actor_id: str) -> BaseState:
        """Wait for an actor to finish and return its final state."""
        task = self._tasks.get(actor_id)
        if task is not None:
            await asyncio.shield(task)
        state = self._store.get(actor_id)
        if state is None:
            raise KeyError(actor_id)
        return state

    async def remove(self, actor_id: str) -> None:
        """Stop an actor and forget it."""
        task = self._tasks.pop(actor_id, None)
        self._runners.pop(actor_id, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._store.delete(actor_id)

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._runners.clear()

    def snapshot(self) -> list[dict[str, Any]]:
        """Live state of every running actor, JSON-ready (includes `waiting_for`)."""
        return [runner.state.model_dump(mode="json") for runner in self._runners.values()]

    def _start(self, state: BaseState, resumed: bool) -> None:
        runner = ActorRunner(state, self._ctx, self._store, resumed=resumed)
        self._runners[state.actor_id] = runner
        task = asyncio.create_task(self._supervise(runner), name=f"actor:{state.kind}:{state.actor_id}")
        self._tasks[state.actor_id] = task
        task.add_done_callback(lambda _t, actor_id=state.actor_id: self._forget(actor_id, _t))

    def _forget(self, actor_id: str, task: asyncio.Task) -> None:
        if self._tasks.get(actor_id) is task:
            del self._tasks[actor_id]
            self._runners.pop(actor_id, None)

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
                runner = ActorRunner(saved, self._ctx, self._store, resumed=True)
                self._runners[actor_id] = runner
