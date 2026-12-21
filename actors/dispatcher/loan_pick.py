"""Which ships a remove / move with `count` (and `role`) means on a borrower, and the note a release leaves."""
from datetime import datetime

from actors.operations import HistoryEntry, Operation
from runtime.control import MoveMembers, RemoveMembers
from runtime.state import BaseState


def pick_with_lent(state: BaseState, command: RemoveMembers | MoveMembers, loans: dict) -> list[str] | None:
    """`count` ships of `role`: the operation's own first (as its members protocol picks them), then ships lent to it
    (they always go back to their lender, or on to the move's target). None: not a count, or nothing is lent."""
    if command.ships is not None or command.count is None:
        return None
    fits = [m for m in state.members() if command.role is None or m.role == command.role]
    lent = [m.ship for m in fits if m.ship in loans and loans[m.ship].borrower == state.actor_id]
    if not lent:
        return None
    own = len([m for m in fits if not m.lent])
    first = min(command.count, own)
    picked = state.pick_members(command.role, None, first) if first else []
    picked = [*picked, *lent[:command.count - first]]
    return picked if len(picked) == command.count else None  # too few: the members protocol refuses


def released(record: Operation, note: str, now: datetime) -> Operation:
    """The record with a history entry: the borrow the operator's release lowered."""
    entry = HistoryEntry(at=now, event="released", status=record.status, note=note)
    return record.model_copy(update={"history": [*record.history, entry][-20:]})
