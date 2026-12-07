"""Running one step, and handing a finished sub-actor back to its caller."""
import logging
from datetime import timedelta

from client.errors import error_code
from runtime.actor.context import Call, Spawn, StepContext
from runtime.actor.registry import _ACTORS, actor_for, backoff_seconds
from runtime.actor.waits import _RunnerBase
from runtime.leases import LeaseConflict
from runtime.state import BaseState, ChildFailed, Status, running_children

log = logging.getLogger(__name__)


class _RunnerSteps(_RunnerBase):
    """Running one step on a copy of the state, and recording a failed one."""

    async def _step(self) -> None:
        work = self.state.model_copy(deep=True)
        path = work.active_path()
        node = path[-1]
        actor = actor_for(node)
        node.busy_until = None
        node.awaiting_nudge = False
        try:
            if self._needs_reconcile:
                await actor.reconcile(node, self._ctx)  # may change the phase, or even finish the node
                self._needs_reconcile = False
                _hand_back(path)
                self.state = work
                return
            consuming_sub = node.sub is not None  # resuming after a finished Call
            consuming_children = bool(node.children)  # resuming after a Spawn
            if consuming_children:
                if self._ctx.supervisor is None:
                    raise SpawnError("this actor spawned children, which needs a Supervisor")
                if node.wait_any:  # whichever have finished by now (the runner waited for at least one, or a timer)
                    node.spawned = self._ctx.supervisor.finished(node.children)
                else:
                    node.spawned = await self._ctx.supervisor.wait_all(node.children)
            still_running = running_children(node)  # taken before the step, which may touch `spawned`
            outcome = await actor.steps[node.phase](node, self._ctx)
            if isinstance(outcome, Spawn):
                _check_spawn(outcome, self._ctx)
            if still_running and outcome is None:
                raise SpawnError(f"cannot finish while {len(still_running)} spawned actor(s) still run")
        except (ChildFailed, SpawnError, LeaseConflict) as error:
            self._fail(permanent=True, error=error)
            return
        except Exception as error:  # noqa: BLE001 - other step errors are retried after reconciling
            self._fail(permanent=actor.is_permanent(error), error=error)
            return

        if consuming_sub:
            node.sub = None
            node.resume = None
        if consuming_children:
            node.children = still_running  # always empty after a wait for all
            node.spawned = []
        node.failures = 0
        node.last_error = None
        node.error_code = None
        if isinstance(outcome, Call):
            node.sub = outcome.child
            node.resume = outcome.then.value
        elif isinstance(outcome, Spawn):
            for child in outcome.children:
                child.parent_id = work.actor_id
            node.children = [*node.children, *(child.actor_id for child in outcome.children)]
            node.wait_any = outcome.wait == "any"
            node.phase = outcome.then
        elif outcome is None:
            node.status = Status.DONE
        else:
            node.phase = outcome
        node.wait_any = node.wait_any and bool(node.children)
        _hand_back(path)
        supervisor = self._ctx.supervisor
        if supervisor is not None:
            try:
                # Lease what the tree now needs (e.g. the ship of a sub-actor just called) before any request
                # uses it; on conflict the step is discarded.
                supervisor.update_claims(work)
                if isinstance(outcome, Spawn):
                    supervisor.lease_children(outcome.children, parent_id=work.actor_id)
            except LeaseConflict as error:
                supervisor.update_claims(self.state)  # back to what the committed state holds
                self._fail(permanent=True, error=error)
                return
        self.state = work
        if isinstance(outcome, Spawn):
            # Parent and children are saved in one transaction: a crash can never leave children without the
            # parent knowing about them (or the reverse), so a resumed parent never spawns duplicates.
            supervisor.spawn(outcome.children, parent=work)

    def _fail(self, permanent: bool, error: Exception) -> None:
        """Record a failed step on the live state (the work copy is discarded)."""
        path = self.state.active_path()
        node = path[-1]
        node.failures += 1
        node.error_code = error_code(error)
        code = f" (error code {node.error_code})" if node.error_code is not None else ""
        node.last_error = f"{type(error).__name__}{code}: {error}"
        log.warning("actor %s (%s) step %s failed (%d): %s", self.state.actor_id, node.kind, node.phase,
                    node.failures, node.last_error)
        if permanent or node.failures >= actor_for(node).max_failures:
            node.status = Status.FAILED
            node.failed_permanently = permanent
            _hand_back(path)
        else:
            node.busy_until = self._ctx.clock.now() + timedelta(seconds=backoff_seconds(node.failures))
            node.awaiting_nudge = False  # the backoff is a plain timer: a nudge or a reload does not cut it short
            self._needs_reconcile = True


class SpawnError(Exception):
    """A Spawn that can never work (no supervisor, or a child kind without an actor). Fails the node at once."""


def _check_spawn(spawn: Spawn, ctx: StepContext) -> None:
    if ctx.supervisor is None:
        raise SpawnError("Spawn needs a Supervisor (StepContext.supervisor is not set)")
    if spawn.wait not in ("all", "any"):
        raise SpawnError(f"Spawn.wait must be 'all' or 'any', not {spawn.wait!r}")
    if not spawn.children:
        raise SpawnError("Spawn needs at least one child")
    for child in spawn.children:
        if child.kind not in _ACTORS:
            raise SpawnError(f"no actor registered for spawned state kind {child.kind!r}")


def _hand_back(path: list[BaseState]) -> None:
    """If the deepest node just finished and was called by a parent, the parent continues at its resume phase."""
    node = path[-1]
    if node.finished and len(path) > 1:
        parent = path[-2]
        parent.phase = parent.phase_type()(parent.resume)
