"""
Operations, read model (design: docs/design/operations.md, step 1).

An operation is what an operator sees of a top-level actor: kind, title, status, members by role, params, origin and
history. Its id is the actor id. The records live in `DispatcherState.operations` (so they outlive the actors and the
process); this package holds only pure code:

- `record.py`: the `Operation` model and the one status enum (starting, running, waiting, paused, done, failed,
  stopped).
- `kinds.py`: the operation kinds (roles, limits, run mode) and which actor kinds make which.
- `describe.py`: status, members, params and title of a state, by kind, without importing the kinds' modules.
- `sync.py`: creating and refreshing records (`note`) and the backfill from stored actors (`adopt`).
- `views.py`: list and detail dicts, read live from the actor while it runs.

The dispatcher keeps the records current (actors/dispatcher/operations.py); HQ reads them (`GET /operations*`).
"""
from actors.operations.describe import members_of, params_of, status_of, title_of
from actors.operations.kinds import KINDS, KindInfo, RoleInfo, kind_info, operation_kind
from actors.operations.limits import LimitReached, check_limits
from actors.operations.record import (
    HistoryEntry,
    Member,
    Operation,
    OperationStatus,
    Origin,
    Outcome,
)
from actors.operations.sync import adopt, is_operation, note, refresh
from actors.operations.views import detail, item

__all__ = [
    "HistoryEntry", "KINDS", "KindInfo", "LimitReached", "Member", "Operation", "OperationStatus", "Origin",
    "Outcome", "RoleInfo", "adopt", "check_limits", "detail", "is_operation", "item", "kind_info", "members_of",
    "note", "operation_kind", "params_of", "refresh", "status_of", "title_of",
]
