"""Who may receive a bought ship (`then`): checked before an order buys anything, and again when the ship is there."""
from actors.jobs import JobRegistry
from actors.multi_ship import AllocationError
from runtime.state import HandActor, HandJob, Then
from runtime.state.members import ReceiverRefuses, UnknownReceiver
from runtime.supervisor import Supervisor

__all__ = ["ReceiverRefuses", "UnknownReceiver", "check_then", "receiver_label", "then_entries"]


def then_entries(then: Then | list[Then] | None) -> list[Then]:
    return [] if then is None else then if isinstance(then, list) else [then]


def check_then(then: Then, supervisor: Supervisor, jobs: JobRegistry) -> None:
    """Raise an AllocationError unless `then` can be carried out now."""
    if isinstance(then, HandJob) and then.job not in jobs:
        raise AllocationError(f"unknown job kind {then.job!r}")
    if isinstance(then, HandActor):
        receiver_label(then, supervisor)


def receiver_label(then: HandActor, supervisor: Supervisor) -> str:
    """What the running operation `then.actor` calls itself as a receiver ("pool", "extraction", ...), asked of its
    members protocol (a role and site are checked). Raises why it cannot take ships."""
    state = supervisor.get(then.actor)
    if state is None:
        raise UnknownReceiver(f"no actor {then.actor}")
    if state.finished or not supervisor.is_running(then.actor):
        raise ReceiverRefuses(f"actor {then.actor} has ended ({state.status.value})")
    state.check_add_members(then.role, [], site=then.site)
    return state.member_label()
