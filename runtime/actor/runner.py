"""ActorRunner: drives one top-level actor until it is DONE, FAILED or CANCELLED."""

from client.scheduler import request_listener, request_priority
from runtime.actor.registry import actor_for
from runtime.actor.step import _RunnerSteps
from runtime.actor.waits import _WaitingListener
from runtime.clock import sleep_until
from runtime.state import BaseState


class ActorRunner(_RunnerSteps):
    """
    Drives one top-level actor (and the sub-actors it calls) until it is DONE, FAILED or CANCELLED.

    Control from outside (pause, resume, cancel, policy changes; see `Supervisor.update`) arrives as changes to the
    committed state, queued with `submit()` and applied only between steps: never while a step is in flight. Waits
    between steps (`busy_until`, spawned children, a pause, `awaiting_nudge`) are interrupted so that a change takes
    effect at once; the step in flight, if any, always finishes first.
    """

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
