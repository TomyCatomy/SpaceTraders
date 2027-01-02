"""ActorRunner: drives one top-level actor until it is DONE, FAILED or CANCELLED."""
from typing import Any, Awaitable

from client.scheduler import request_listener, request_priority, request_source
from runtime.actor.current import current_actor
from runtime.actor.registry import actor_for
from runtime.actor.step import _RunnerSteps
from runtime.actor.waits import _WaitingListener
from runtime.clock import sleep_until
from runtime.state import BaseState
from runtime.state.progress import start_progress


class ActorRunner(_RunnerSteps):
    """
    Drives one top-level actor (and the sub-actors it calls) until it is DONE, FAILED or CANCELLED.

    Control from outside (pause, resume, cancel, policy changes; see `Supervisor.update`) arrives as changes to the
    committed state, queued with `submit()` and applied only between steps: never while a step is in flight. Waits
    between steps (`busy_until`, spawned children, a pause, `awaiting_nudge`) are interrupted so that a change takes
    effect at once; the step in flight, if any, always finishes first.
    """

    async def run(self) -> BaseState:
        current_actor.set(self.state.actor_id)
        request_source.set(self.state.kind)
        self._listener = _WaitingListener()
        request_listener.set(self._listener)
        start_progress(self.state, self._ctx.clock.now())
        while not await self._turn():
            pass
        if self._ctx.budget is not None:
            self._ctx.budget.release_owner(self.state.actor_id)  # its claims end with it (cancel, failure, done)
        return self.state

    async def _turn(self) -> bool:
        """Apply the queued changes, wait as the state asks, then run a step. True once the actor has finished."""
        self._apply_changes()
        if self.state.finished:
            return True
        if self.state.paused:
            await self._wait_paused()
        elif await self._wait_before_step(self.state.active_path()[-1]):
            request_priority.set(actor_for(self.state).priority_for(self.state))
            await self._step()
            self._store.save(self.state)
            self._committed()
        return False

    async def _wait_paused(self) -> None:
        self.state.waiting_for = "paused"
        await self._wake.wait()
        self.state.waiting_for = None

    async def _wait_before_step(self, leaf: BaseState) -> bool:
        """Wait until the leaf's next step is due. False if a change or nudge came first: look again."""
        if not await self._wait_for_turn(leaf):
            return False
        self._nudged = False
        self._listener.node = leaf
        if not self._waits_for_all(leaf):
            return True
        return await self._labelled(leaf, f"{len(leaf.children)} spawned actor(s)",
                                    self._ctx.supervisor.wait_all(leaf.children))

    async def _wait_for_turn(self, leaf: BaseState) -> bool:
        watching = self._watching(leaf)
        if watching and leaf.awaiting_nudge and self._nudged:
            return True  # a wait-any node that also awaits a nudge was nudged: look now
        if watching:
            self._listener.node = leaf
            return await self._labelled(leaf, f"any of {len(leaf.children)} spawned actor(s)", self._watch(leaf))
        if leaf.awaiting_nudge:  # look now if nudged (maybe during its last step) or reloaded (a nudge may be lost)
            return self._needs_reconcile or self._nudged or await self._wait_parked(leaf)
        return await self._wait_busy(leaf)

    async def _wait_busy(self, leaf: BaseState) -> bool:
        if leaf.busy_until is None:
            return True
        return await self._interruptible(sleep_until(self._ctx.clock, leaf.busy_until + self._ctx.wait_margin))

    def _watching(self, leaf: BaseState) -> bool:
        """A wait-any node with running children waits for one of them or for `busy_until`, whichever is first."""
        return (leaf.wait_any and bool(leaf.children) and leaf.sub is None and not self._needs_reconcile
                and self._ctx.supervisor is not None)

    def _waits_for_all(self, leaf: BaseState) -> bool:
        return (bool(leaf.children) and not leaf.wait_any and not self._needs_reconcile
                and self._ctx.supervisor is not None)

    async def _wait_parked(self, leaf: BaseState) -> bool:
        self.parked = True
        woke = await self._interruptible(self._park(leaf))
        self.parked = False
        return woke

    async def _labelled(self, leaf: BaseState, label: str, awaitable: Awaitable[Any]) -> bool:
        """`_interruptible`, showing `label` as what the leaf is waiting for."""
        leaf.waiting_for = label
        done = await self._interruptible(awaitable)
        leaf.waiting_for = None
        return done
