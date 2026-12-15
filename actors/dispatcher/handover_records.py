"""The dispatcher state changes of a handover: recording it, and settling it."""
from datetime import datetime

from actors.dispatcher.policy import DispatcherState, Handover
from actors.operations import OperationStatus, members_of, note, title_of
from runtime.state import BaseState, Handed


def _record(d: DispatcherState, record: Handover) -> None:
    d.handovers[record.ship] = record
    d.ships.setdefault(record.ship, record.info)
    if record.ship not in d.held:
        d.held.append(record.ship)


def _settled(d: DispatcherState, ship: str, handed: Handed) -> None:
    d.handovers.pop(ship, None)
    if handed.to != "held":
        d.held = [s for s in d.held if s != ship]


def _first_started(d: DispatcherState, job: BaseState, now: datetime) -> None:
    """An operation bought before it existed got its first ship and started: the record runs, nothing waits."""
    pending = d.starts.pop(job.actor_id, None)
    record = d.operations.get(job.actor_id)
    if record is not None and record.status is OperationStatus.STARTING:
        title = pending.title if pending and pending.title else title_of(job, members_of(job))
        d.operations[job.actor_id] = record.model_copy(update={
            "status": OperationStatus.RUNNING, "started_at": now, "status_since": now, "title": title,
            "actor_kind": job.kind})
    note(d.operations, job, now)
