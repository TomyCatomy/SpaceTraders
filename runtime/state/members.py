"""The members protocol's value types and errors: who is in an operation, in which role, and why a change is refused."""
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel


class AllocationError(ValueError):
    """An erroneous add or remove; nothing was changed. `code` names the refusal for callers (the base: bad_params)."""
    code = "bad_params"


class NotAPool(AllocationError):
    """The actor is unknown, not an operation that takes ships, or not running."""
    code = "not_running"


class UnknownShip(AllocationError):
    """No such ship in the fleet."""
    code = "unknown_ship"


class PrerequisitesNotMet(AllocationError):
    """The ship does not meet the role's prerequisites."""
    code = "prerequisites_not_met"


class ShipLeased(AllocationError):
    """Another actor holds the ship."""
    code = "ship_in_operation"


class ShipAlreadyHeld(AllocationError):
    """The ship is already in this operation."""
    code = "ship_already_member"


class ShipNotHeld(AllocationError):
    """The ship is not in this operation."""
    code = "ship_not_member"


class RoleNotLive(AllocationError):
    """The role cannot change while the operation runs (or not at this point of it)."""
    code = "role_not_live"


class ShipOnLoan(ShipNotHeld):
    """The ship is lent out: only its borrower can release it (`fix` names that request)."""
    code = "ship_on_loan"

    def __init__(self, message: str, fix: list | None = None, blocked_by: list[str] | None = None):
        super().__init__(message)
        self.fix, self.blocked_by = fix or [], blocked_by or []


class ShipBusy(RoleNotLive):
    """A lent ship is mid-lot for its borrower and the request cannot wait for it to finish."""
    code = "ship_busy_for_borrower"


class NotEnoughShips(AllocationError):
    """Asked to remove more ships than the operation holds."""
    code = "not_enough_ships"


class Member(BaseModel):
    """A ship in an operation with its role (and the site it works at, for kinds with sites)."""
    ship: str
    role: str
    site: str | None = None
    lent: bool = False  # on loan to or from another actor (borrowed buyer, lent pool ship)


@dataclass(frozen=True)
class RoleSpec:
    """What an operation says about one role: whether ships may join and leave it while it runs (`live`), how many
    it wants (`min`, `max`), whether a ship needs a site there, and `prerequisites` (an object with
    `problems(ship_info) -> list[str]`, e.g. a pool's `ShipPrerequisites`; None: any ship)."""
    live: bool = True
    min: int = 0
    max: int | None = None
    site: bool = False
    prerequisites: Any = None


@dataclass
class Removal:
    """What `remove_members` did: the ships `removed`; `copies`, the running actors of removed ships that still hold
    them until they end; `finishing`, the removed ships that stay busy until their cycle or task ends (None: whoever
    asked works that out from the lease table)."""
    removed: list[str] = field(default_factory=list)
    copies: list[str] = field(default_factory=list)
    finishing: list[str] | None = None
    note: str | None = None  # a loan release that lowered the borrower's `borrow`: what it says (for the history)


class UnknownReceiver(AllocationError):
    """A handover names an actor that does not exist (NOT_FOUND)."""
    code = "unknown_operation"


class ReceiverRefuses(AllocationError):
    """A handover names an actor that has ended or does not take ships (CONFLICT)."""
    code = "not_accepting_ships"


class UnknownKind(AllocationError):
    """A job (operation) kind that is not registered."""
    code = "unknown_kind"


class JobDeclined(AllocationError):
    """The job's factory has nothing to do for the ship now."""
    code = "job_declined"
