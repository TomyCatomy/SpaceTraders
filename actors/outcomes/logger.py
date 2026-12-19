"""The opportunity logger: opens each operation's outcome, refines its estimate while it runs, closes it at its end."""
import asyncio
import logging
from datetime import datetime, timedelta

from actors.operations import is_operation, operation_kind
from actors.outcomes.estimate import Estimate, estimate
from actors.outcomes.purchases import PurchaseLog
from runtime.events import EventFilter, EventType
from runtime.outcomes import close_outcome, note_outcome
from runtime.state import BaseState, Status
from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)

REFINE_EVERY = timedelta(minutes=10)  # an operation's estimate is looked at this often (game time)
_STATUS = {Status.DONE: "done", Status.FAILED: "failed", Status.CANCELLED: "stopped"}


class OutcomeLogger:
    """
    Follows the supervisor's events (nothing in an actor's steps): a top-level operation whose kind has an estimate
    (estimate.py) gets an outcome row `op:<id>` when first seen (also after a restart: the write is idempotent) and a
    refined estimate whenever it changed, at most every REFINE_EVERY; the finish listener closes it, and `start()`
    closes the rows whose operation ended while nobody watched. Bought ships' rows are purchases.py's.
    """

    def __init__(self, supervisor: Supervisor) -> None:
        self._supervisor = supervisor
        self._seen: dict[str, tuple[datetime, Estimate | None]] = {}
        self._started: dict[str, datetime] = {}  # when the operation was first seen (its ledger window opens)
        self._purchases = PurchaseLog(supervisor)
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        types = {EventType.STARTED.value, EventType.STEP.value}
        subscription = self._supervisor.events.subscribe(EventFilter(types=types))
        self._task = asyncio.create_task(self._serve(subscription))
        self._supervisor.add_finish_listener(self._finished)
        for state in self._supervisor.running():
            self._observe(state)
        self._close_orphans()

    async def stop(self) -> None:
        self._supervisor.remove_finish_listener(self._finished)
        if self._task is not None:
            self._task.cancel()

    async def _serve(self, subscription) -> None:
        async for event in subscription:
            try:
                state = self._supervisor.get(event.actor_id) if event.actor_id else None
                if state is not None and not state.finished:
                    self._observe(state)
                self._purchases.sweep()
            except Exception:  # noqa: BLE001 - the log must never stop the operations
                log.exception("opportunity log after %s failed", event.type)

    def _observe(self, state: BaseState) -> None:
        if not is_operation(state):
            return
        now = self._supervisor.ctx.clock.now()
        if state.kind == "buy_ships":
            return self._purchases.observe(state, now)
        self._started.setdefault(state.actor_id, now)
        previous = self._seen.get(state.actor_id)
        if previous is not None and now - previous[0] < REFINE_EVERY:
            return
        found = estimate(state)
        if found is not None and (previous is None or previous[1] != found):
            self._seen[state.actor_id] = (now, found)
            self._note(state, found, now)

    def _note(self, state: BaseState, found: Estimate, now: datetime) -> None:
        note_outcome(self._supervisor.ctx.cache, f"op:{state.actor_id}", kind=operation_kind(state),
                     operation_id=state.actor_id, at=self._started.setdefault(state.actor_id, now),
                     expected=found.expected, expected_per_hour=found.per_hour, source=found.source,
                     inputs=found.inputs)

    def _finished(self, state: BaseState) -> None:
        if not is_operation(state):
            return
        now = self._supervisor.ctx.clock.now()
        if state.kind == "buy_ships":
            return self._purchases.observe(state, now)
        found = estimate(state)
        if found is not None:  # its last word, then the ledger's
            self._note(state, found, now)
            close_outcome(self._supervisor.ctx.cache, f"op:{state.actor_id}", now, _STATUS.get(state.status, "done"))
        self._seen.pop(state.actor_id, None)
        self._started.pop(state.actor_id, None)

    def _close_orphans(self) -> None:
        """Rows still open whose operation is no longer running (it ended while the logger was not there)."""
        reader = getattr(self._supervisor.ctx.cache, "reader", None)
        now = self._supervisor.ctx.clock.now()
        for row in reader.outcomes(now, limit=None) if reader is not None else []:
            if row.status == "open" and row.key.startswith("op:") and not self._supervisor.is_running(row.operation_id):
                state = self._supervisor.get(row.operation_id)
                close_outcome(self._supervisor.ctx.cache, row.key, now,
                              _STATUS.get(state.status, "stopped") if state is not None else "stopped")
        self._purchases.restore(reader, now)
