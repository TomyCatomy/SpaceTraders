"""Response model of `GET /overview` (design: docs/design/operations.md, 2.5)."""
from pydantic import BaseModel

from hq.fleet_schemas import RequestView
from hq.stalled_schemas import StalledCounts
from hq.usage_schemas import SchedulerView


class NetPerHour(BaseModel):
    """Net credits (earned less spent, from the ledger) per hour over the last hour and the last 24 hours."""
    last_hour: float = 0.0
    last_24h: float = 0.0


class OverviewOperation(BaseModel):
    id: str
    kind: str
    title: str
    status: str
    ships: int
    net_last_hour: int  # the ledger's net of this operation's actor over the last hour


class AttentionSubject(BaseModel):
    kind: str  # operation | ship | automation
    id: str | None


class AttentionItem(BaseModel):
    code: str  # stalled_operation | idle_ship | automation_off | operation_failed | operation_waiting
    subject: AttentionSubject
    message: str
    fix: list[RequestView]  # ready-made requests that deal with it


class Overview(BaseModel):
    """The first screen: money, the fleet by state, the running operations and what needs a look."""
    credits: int | None  # our agent as last cached; None: not cached yet
    net_per_hour: NetPerHour | None  # None without a cache (no ledger)
    ships_by_state: dict[str, int]  # idle, working, incoming, held
    operations_by_status: dict[str, int]  # running operations (the operator kinds) by status
    operations: list[OverviewOperation]
    stalled: StalledCounts
    attention: list[AttentionItem]
    api_load: SchedulerView | None  # the API scheduler's queue; None without one
