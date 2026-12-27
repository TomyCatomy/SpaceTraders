"""Keeping the records in step with the top-level actors (pure functions over `DispatcherState.operations`)."""
from collections.abc import Callable
from datetime import datetime

from actors.operations.describe import members_of, outcome_reason, params_of, status_of, title_of
from actors.operations.kinds import job_kind, kind_info, operation_kind
from actors.operations.record import (
    HISTORY_LIMIT,
    KEEP_FINISHED,
    KEEP_FINISHED_INTERNAL,
    HistoryEntry,
    Operation,
    OperationStatus,
    Origin,
    Outcome,
)
from runtime.state import BaseState

Records = dict[str, Operation]


def is_operation(state: BaseState) -> bool:
    """Every top-level actor but the dispatcher itself (spawned actors belong to their parent's operation)."""
    return state.parent_id is None and state.kind != "dispatcher"


def note(records: Records, state: BaseState, now: datetime, *, origin: Origin | None = None, job: str | None = None,
         adopted: bool = False, at: datetime | None = None, prune: bool = True) -> Operation:
    """Create the record of top-level `state` if it has none (`adopted`: found already running or finished, so its
    start time is unknown), then bring it up to date. `job` is the dispatcher job that made it, which names its kind;
    an explicit `origin` or `job` also corrects an existing record. `at` is when the change happened (default `now`)."""
    record = records.get(state.actor_id) or _create(state, now, origin or Origin(), job, adopted)
    if origin is not None or job is not None:  # the dispatcher's word beats a record the event made first
        record = _classify(record, origin, job)
    records[state.actor_id] = record = _refresh(record, state, at or now)
    if prune:  # False: a caller noting many prunes once after them
        prune_records(records)
    return record


def adopt(records: Records, states: list[BaseState], now: datetime, updated: dict[str, datetime]) -> None:
    """Backfill: a record for every top-level actor that has none (idempotent); finished ones end when last saved."""
    for state in states:
        if is_operation(state) and (state.actor_id not in records or not records[state.actor_id].finished):
            note(records, state, now, adopted=state.actor_id not in records,
                 at=updated.get(state.actor_id) if state.finished else None, prune=False)
    prune_records(records)


def refresh(records: Records, running: list[BaseState], lookup: Callable[[str], BaseState | None],
            now: datetime) -> None:
    """Bring the records up to date with the actors as they are (the dispatcher does it every scan): a record for each
    running top-level actor that has none, and the unfinished records whose actor changed or has finished."""
    for state in running:
        if is_operation(state) and state.actor_id not in records:
            note(records, state, now, adopted=True, prune=False)
    for record in [r for r in records.values() if not r.finished]:
        state = lookup(record.id)
        if state is not None and _lifecycle(state) is not record.status:
            note(records, state, now, prune=False)
    prune_records(records)


def _classify(record: Operation, origin: Origin | None, job: str | None) -> Operation:
    kind = (job and job_kind(job)) or record.kind
    return record.model_copy(update={"origin": origin or record.origin, "kind": kind,
                                     "internal": kind_info(kind).internal})


def _create(state: BaseState, now: datetime, origin: Origin, job: str | None, adopted: bool) -> Operation:
    kind = (job and job_kind(job)) or operation_kind(state)
    internal = kind_info(kind).internal
    members = members_of(state)
    entry = HistoryEntry(at=None if adopted else now, event="adopted" if adopted else "started",
                         status=OperationStatus.RUNNING)
    return Operation(id=state.actor_id, kind=kind, actor_kind=state.kind, title=title_of(state, members),
                     internal=internal, status=OperationStatus.RUNNING, params={} if internal else params_of(state),
                     origin=origin, started_at=None if adopted else now, members=members, history=[entry])


def _refresh(record: Operation, state: BaseState, at: datetime) -> Operation:
    update: dict = {"members": members_of(state)}
    lifecycle = _lifecycle(state)
    if lifecycle is not record.status:
        event = "finished" if state.finished else "paused" if state.paused else "resumed"
        entry = HistoryEntry(at=at, event=event, status=lifecycle)
        update |= {"history": [*record.history, entry][-HISTORY_LIMIT:], "status": lifecycle, "status_since": at}
    if state.finished and record.finished_at is None:
        update |= {"finished_at": at, "outcome": Outcome(status=lifecycle, reason=outcome_reason(state))}
    return record.model_copy(update=update)


def _lifecycle(state: BaseState) -> OperationStatus:
    """The status as recorded: finished, paused or running (waiting and starting are read live)."""
    status = status_of(state)
    return OperationStatus.RUNNING if status in (OperationStatus.WAITING, OperationStatus.STARTING) else status


def prune_records(records: Records) -> None:
    """Drop the oldest finished records beyond the limits: the dispatcher's state is copied and saved every step."""
    for internal, keep in ((False, KEEP_FINISHED), (True, KEEP_FINISHED_INTERNAL)):
        done = sorted((r for r in records.values() if r.finished and r.internal is internal),
                      key=lambda r: (r.finished_at is not None, r.finished_at))
        for record in done[:-keep] if len(done) > keep else []:
            del records[record.id]
