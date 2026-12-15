"""Who may receive a bought ship (`then`): checked before an order buys anything, and again when the ship is there."""
from actors.extraction import ExtractionState
from actors.jobs import JobRegistry
from actors.multi_ship import AllocationError, MultiShipState
from runtime.state import HandActor, HandJob, Then
from runtime.supervisor import Supervisor


class UnknownReceiver(AllocationError):
    """`then` names an actor that does not exist (NOT_FOUND)."""


class ReceiverRefuses(AllocationError):
    """`then` names an actor that has ended or does not take ships (CONFLICT)."""


def then_entries(then: Then | list[Then] | None) -> list[Then]:
    return [] if then is None else then if isinstance(then, list) else [then]


def check_then(then: Then, supervisor: Supervisor, jobs: JobRegistry) -> None:
    """Raise an AllocationError unless `then` can be carried out now."""
    if isinstance(then, HandJob) and then.job not in jobs:
        raise AllocationError(f"unknown job kind {then.job!r}")
    if isinstance(then, HandActor):
        receiver_kind(then, supervisor)


def receiver_kind(then: HandActor, supervisor: Supervisor) -> str:
    """How the running actor `then.actor` takes ships: "pool" or "extraction". Raises why it cannot take them."""
    state = supervisor.get(then.actor)
    if state is None:
        raise UnknownReceiver(f"no actor {then.actor}")
    if state.finished or not supervisor.is_running(then.actor):
        raise ReceiverRefuses(f"actor {then.actor} has ended ({state.status.value})")
    if isinstance(state, MultiShipState):
        if then.role is not None or then.site is not None:
            raise AllocationError(f"pool {then.actor} takes ships without a role or site")
        return "pool"
    if isinstance(state, ExtractionState):
        if then.role is None:
            raise AllocationError(f"extraction {then.actor} needs a role (extractor, transport, store, surveyor)")
        if then.role != "transport" and then.site is None:
            raise AllocationError(f"a {then.role} needs a site")
        return "extraction"
    raise ReceiverRefuses(f"actor {then.actor} ({state.kind}) does not take ships")
