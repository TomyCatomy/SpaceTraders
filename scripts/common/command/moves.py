"""The command ship into and out of a trade pool. A running contract is never interrupted: the ship joins once no
actor holds it, and leaves a pool only with an empty hold."""
from scripts.common.actions import Action
from scripts.common.api import AddMembers, RemoveMembers


def join_pool(ship: str, pool_id: str | None, leased: bool, make: type[Action] = Action) -> Action:
    if pool_id is None:
        return make("command:join", "the command ship trades once the trade pool exists")
    if leased:
        return make("command:join", f"{ship} finishes its contract before it trades in the pool")
    return make("command:join", f"{ship} joins the trade pool {pool_id}",
                AddMembers(operation_id=pool_id, ships=[ship]))


def leave_pool(ship: str, cargo_units: int, pool_id: str, why: str, make: type[Action] = Action) -> Action:
    if cargo_units > 0:
        return make("command:leave", f"{ship} still holds cargo from trading; it leaves the pool when empty")
    return make("command:leave", f"{ship} leaves the trade pool {pool_id} {why}",
                RemoveMembers(operation_id=pool_id, ships=[ship], release=True))
