"""Running one step on a copy of the state, and recording a failed one."""
import logging
from datetime import timedelta
from typing import TYPE_CHECKING

from client.errors import error_code, is_transient_error
from runtime.actor.context import Outcome, Spawn
from runtime.actor.outcome import Attempt, SpawnError, apply_outcome, check_outcome, hand_back
from runtime.actor.registry import Actor, actor_for, backoff_seconds
from runtime.actor.waits import _RunnerBase
from runtime.leases import LeaseConflict
from runtime.state import BaseState, ChildFailed, Status, running_children
from runtime.state.copying import copy_state
from runtime.state.progress import note_step

if TYPE_CHECKING:
    from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)


class _RunnerSteps(_RunnerBase):
    """Running one step on a copy of the state, and recording a failed one."""

    async def _step(self) -> None:
        work = copy_state(self.state)
        path = work.active_path()
        actor = actor_for(path[-1])
        try:
            attempt = await self._attempt(work, path, actor)
        except Exception as error:  # noqa: BLE001 - recorded on the state; most are retried after reconciling
            return self._fail(permanent=_is_permanent(actor, error), error=error)
        if attempt is not None:
            self._commit_step(work, path, attempt)

    async def _attempt(self, work: BaseState, path: list[BaseState], actor: type[Actor]) -> Attempt | None:
        """Reconcile the leaf (None), or run its step on `work`."""
        node = path[-1]
        node.busy_until, node.awaiting_nudge = None, False
        if self._needs_reconcile:
            return await self._reconcile(work, path, actor)
        attempt = Attempt(consumed_sub=node.sub is not None, consumed_children=bool(node.children))
        await self._collect_children(node)
        attempt.still_running = running_children(node)  # taken before the step, which may touch `spawned`
        attempt.outcome = await actor.steps[node.phase](node, self._ctx)
        check_outcome(attempt, self._ctx)
        return attempt

    async def _reconcile(self, work: BaseState, path: list[BaseState], actor: type[Actor]) -> None:
        await actor.reconcile(path[-1], self._ctx)  # may change the phase, or even finish the node
        self._needs_reconcile = False
        hand_back(path)
        self.state = work

    async def _collect_children(self, node: BaseState) -> None:
        """Resuming after a Spawn (if it is): the children that have finished, as `node.spawned`."""
        supervisor = self._ctx.supervisor
        if not node.children:
            return
        if supervisor is None:
            raise SpawnError("this actor spawned children, which needs a Supervisor")
        if node.wait_any:  # whichever have finished by now (the runner waited for at least one, or a timer)
            node.spawned = supervisor.finished(node.children)
        else:
            node.spawned = await supervisor.wait_all(node.children)

    def _commit_step(self, work: BaseState, path: list[BaseState], attempt: Attempt) -> None:
        apply_outcome(path[-1], work.actor_id, attempt)
        hand_back(path)
        if not self._lease(work, attempt.outcome):
            return
        self.state = work
        note_step(work, self._ctx.clock.now())
        if isinstance(attempt.outcome, Spawn):
            # Parent and children are saved in one transaction: a crash can never leave children without the
            # parent knowing about them (or the reverse), so a resumed parent never spawns duplicates.
            self._ctx.supervisor.spawn(attempt.outcome.children, parent=work)

    def _lease(self, work: BaseState, outcome: Outcome) -> bool:
        """Lease what the tree now needs (e.g. the ship of a sub-actor just called) before any request uses it. On
        conflict the step is discarded: False."""
        supervisor = self._ctx.supervisor
        try:
            if supervisor is not None:
                _claim(supervisor, work, outcome)
            return True
        except LeaseConflict as error:
            supervisor.update_claims(self.state)  # back to what the committed state holds
            self._fail(permanent=True, error=error)
            return False

    def _fail(self, permanent: bool, error: Exception) -> None:
        """Record a failed step on the live state (the work copy is discarded)."""
        path = self.state.active_path()
        node = path[-1]
        _record_error(node, error)
        self.state.idle_steps += 1  # a failed step gets nothing done (runtime/state/progress.py)
        log.warning("actor %s (%s) step %s failed (%d): %s", self.state.actor_id, node.kind, node.phase,
                    node.failures + node.outages, node.last_error)
        if permanent or node.failures >= actor_for(node).max_failures:
            node.status, node.failed_permanently = Status.FAILED, permanent
            hand_back(path)
        else:
            self._back_off(node)

    def _back_off(self, node: BaseState) -> None:
        node.busy_until = self._ctx.clock.now() + timedelta(seconds=backoff_seconds(node.failures + node.outages))
        node.awaiting_nudge = False  # the backoff is a plain timer: a nudge or a reload does not cut it short
        self._needs_reconcile = True


def _is_permanent(actor: type[Actor], error: Exception) -> bool:
    return isinstance(error, (ChildFailed, SpawnError, LeaseConflict)) or actor.is_permanent(error)


def _claim(supervisor: "Supervisor", work: BaseState, outcome: Outcome) -> None:
    supervisor.update_claims(work)
    if isinstance(outcome, Spawn):
        supervisor.lease_children(outcome.children, parent_id=work.actor_id)


def _record_error(node: BaseState, error: Exception) -> None:
    if is_transient_error(error):
        node.outages += 1  # never counts towards `max_failures`: an outage passes on its own
    else:
        node.failures += 1
    node.error_code = error_code(error)
    code = f" (error code {node.error_code})" if node.error_code is not None else ""
    node.last_error = f"{type(error).__name__}{code}: {error}"
