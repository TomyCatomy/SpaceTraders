"""
Operations, read model (design: docs/design/operations.md, step 1).

An operation is what an operator sees of a top-level actor: kind, title, status, members by role, params, origin and
history. Its id is the actor id. The records live in `DispatcherState.operations` (so they outlive the actors and the
process); this package holds only pure code:

- `record.py`: the `Operation` model and the one status enum (starting, running, waiting, paused, done, failed,
  stopped).
- `kinds.py`: `OPERATION_KINDS` (roles, limits, run mode, params model) and which actor kinds make which;
  `params.py` (the params models, `x-live`), `needs.py` (prerequisites read from the cache), `plan.py` / `roles.py`
  (a start request checked and turned into a job's params), `live.py` (changing live params), `pending.py` (an
  operation that waits for its first bought ship).
- `describe.py`: status, members, params and title of a state, by kind, without importing the kinds' modules.
- `sync.py`: creating and refreshing records (`note`) and the backfill from stored actors (`adopt`).
- `views.py`: list and detail dicts, read live from the actor while it runs.
- `running.py`: the state fields a controller reads over `GET /observation`.

The dispatcher keeps the records current (actors/dispatcher/operations.py); HQ reads them (`GET /operations*`).
"""
from actors.operations.describe import members_of, params_of, status_of, title_of
from actors.operations.kinds import OPERATION_KINDS, KindInfo, RoleInfo, kind_info, operation_kind
from actors.operations.limits import LimitReached, check_kind_limits, check_limits
from actors.operations.needs import Need, needs, shipyard_need
from actors.operations.pending import PendingStart, QueuedOrder
from actors.operations.plan import Buy, Plan, Slot, make_plan, order_groups
from actors.operations.record import (
    FINISHED,
    HistoryEntry,
    Member,
    Operation,
    OperationStatus,
    Origin,
    Outcome,
)
from actors.operations.roles import job_params
from actors.operations.running import actor_view
from actors.operations.sync import adopt, is_operation, note, prune_records, refresh
from actors.operations.views import detail, item

__all__ = [
    "FINISHED",
    "Buy", "order_groups", "HistoryEntry", "KindInfo", "LimitReached", "Member", "Need", "OPERATION_KINDS", "Operation",
    "OperationStatus", "Origin", "Outcome", "PendingStart", "Plan", "QueuedOrder", "RoleInfo", "Slot", "actor_view",
    "adopt",
    "check_kind_limits", "check_limits", "detail", "is_operation", "item", "job_params", "kind_info", "make_plan",
    "members_of", "needs", "note", "operation_kind", "params_of", "prune_records",
    "refresh", "shipyard_need", "status_of", "title_of",
]
