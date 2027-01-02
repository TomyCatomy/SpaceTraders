"""HQ's answers to the reads only the expand script makes (`hq.py`, which re-exports them)."""
from typing import Any

from pydantic import BaseModel


class SystemView(BaseModel):
    system: str
    claimed_by: str
    depth: int
    reached: bool
    first_read_complete: bool | None = None


class ProbeView(BaseModel):
    ship: str
    system: str
    role: str
    step: str
    supply: int = 0


class ExploreView(BaseModel):
    """`GET /explore`."""
    actor_id: str
    systems: list[SystemView]
    probes: list[ProbeView]
    frontier: list[str]
    bought: int = 0
    spent: int = 0
    waiting: str | None = None


class Member(BaseModel):
    ship: str
    role: str


class Operation(BaseModel):
    id: str
    kind: str
    status: str
    ships: list[Member] = []
    params: dict[str, Any] = {}
    labels: list[str] = []


class Route(BaseModel):
    description: str
    credits_per_hour: float


class Routes(BaseModel):
    routes: list[Route]


class Leg(BaseModel):
    good: str
    buy_market: str
    sell_market: str
    units: int
    buy_volume: int
    sell_volume: int
    cost: int
    revenue: int
    fuel_cost: int


class IntraRoute(BaseModel):
    credits_per_hour: float
    cycle_seconds: float  # there and back
    plan: Leg


class IntraRoutes(BaseModel):
    routes: list[IntraRoute]


class TradeTotals(BaseModel):
    net: int


class Trades(BaseModel):
    """`GET /trades`."""
    totals: TradeTotals


class Connection(BaseModel):
    gate: str
    under_construction: bool | None = None  # None: not known


class Gate(BaseModel):
    connections: list[Connection]


class Hold(BaseModel):
    capacity: int


class Incoming(BaseModel):
    cargo: Hold


class Order(BaseModel):
    order: dict[str, int] = {}


class EndedOrder(BaseModel):
    """`GET /ships/orders`."""
    actor_id: str
    status: str
    skipped: dict[str, str] = {}
    last_error: str | None = None
    bought: list[dict[str, Any]] = []


class Actor(BaseModel):
    state: Order


class Waterline(BaseModel):
    waterline: float
    queued: int
    added: int


class Ranking(BaseModel):
    latest: Waterline | None
