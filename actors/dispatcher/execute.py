"""START's other two choices: add an idle ship to a running operation, and open a purchase for a target."""
import logging
from datetime import datetime, timedelta

from actors.dispatcher.policy import DispatcherState
from actors.members import MembersControl
from runtime.events import EventType
from runtime.leases import LeaseConflict, ship_lease
from runtime.state.members import AllocationError
from runtime.supervisor import Supervisor

log = logging.getLogger(__name__)
JOIN_RETRY = timedelta(minutes=1)  # a ship an operation refused is not offered again for this long


async def join(s: DispatcherState, supervisor: Supervisor, now: datetime) -> None:
    """Add the chosen ship to its operation (one change on that actor). A refusal (it filled up, the ship was taken
    since PLAN) only holds the ship back for `JOIN_RETRY`; after a crash that already did it, the ship is leased."""
    choice = s.pending_join
    try:
        await MembersControl(supervisor, lambda: s.ships).add(choice.operation, choice.role, [choice.ship])
    except (AllocationError, LeaseConflict) as error:
        log.info("dispatcher: %s did not join %s: %s", choice.ship, choice.operation, error)
        if not supervisor.leases.snapshot().get(ship_lease(choice.ship)):
            s.retry_after[choice.ship] = now + JOIN_RETRY
        return
    supervisor.emit(EventType.JOB_STARTED, s, detail={"ship": choice.ship, "joined": choice.operation,
                                                      "role": choice.role, "rule": choice.rule})


def order(s: DispatcherState, supervisor: Supervisor) -> None:
    """Start the purchase PLAN built for a target (unless it was, before a crash) and note it on the target and as
    one of the operation's orders (so stopping the operation cancels it)."""
    purchase, operation = s.pending, s.pending_target
    if supervisor.get(purchase.actor_id) is None:
        supervisor.add(purchase)
    target = s.targets.get(operation)
    if target is not None:
        target.order, target.last_error = purchase.actor_id, None
        s.operation_orders[operation] = [*s.operation_orders.get(operation, []), purchase.actor_id]
