"""Response models of the HQ API (request bodies reuse the domain models: DispatcherPolicy, Command)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from actors.dispatcher import Assignment
from actors.jobs import ShipInfo
from models.agents.agent import Agent
from models.fleet.ship import Ship
from models.systems.market import Market
from models.systems.shipyard import Shipyard


class ActorView(BaseModel):
    """A top-level actor: the commonly needed fields, plus its whole state (`state`, kind-specific) as JSON."""
    actor_id: str
    kind: str
    phase: str
    status: str
    paused: bool = False
    parent_id: str | None = None
    busy_until: datetime | None = None
    awaiting_nudge: bool = False
    waiting_for: str | None = None  # the API request it is queued on (live actors only)
    failures: int = 0
    last_error: str | None = None
    state: dict[str, Any]

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> "ActorView":
        fields = {name: state[name] for name in cls.model_fields if name != "state" and name in state}
        return cls(**fields, state=state)


class EventsSnapshot(BaseModel):
    """`GET /events` `snapshot` message: the running actors (as GET /actors, filtered like the stream) as of event
    `seq`; apply the events after it."""
    seq: int
    actors: list[ActorView]


class ActorCounts(BaseModel):
    running: int  # running top-level actors, paused ones included
    paused: int
    by_kind: dict[str, int]


class LeaseView(BaseModel):
    resource: str  # e.g. "ship:SHIP-1"
    ship: str | None  # the ship symbol, or None for a non-ship resource
    actor_id: str
    actor_kind: str | None
    actor_paused: bool
    ship_data: dict[str, Any] | None  # the cache's copy of the ship (Ship JSON), if cached
    ship_fetched_at: datetime | None


class DispatcherShip(ShipInfo):
    """A ship as of the dispatcher's last scan, with who holds it and what the dispatcher knows about it."""
    held_by: list[str]  # actors holding its lease
    assignment: Assignment | None  # the dispatcher job running on it
    reserved: bool  # policy.reserved: never assigned by the dispatcher
    held: bool  # its dispatcher job was cancelled: not reassigned until the next policy change
    job_failures: int
    retry_after: datetime | None
    last_outcome: str | None


class ShipView(BaseModel):
    symbol: str
    dispatcher: DispatcherShip | None  # None if the dispatcher has not scanned this ship (yet)
    cached: Ship | None  # the cache's copy, None if not cached
    cached_at: datetime | None


class JobView(BaseModel):
    name: str
    description: str


class MarketView(BaseModel):
    symbol: str
    market: Market  # the latest read; `tradeGoods` from the last read that had prices
    fetched_at: datetime  # the latest read (listings)
    prices_at: datetime | None  # when the trade goods were read; None if prices were never seen


class GoodPriceView(BaseModel):
    market: str
    system: str
    good: str
    listing: str  # EXPORT / IMPORT / EXCHANGE
    purchase_price: int  # what we pay per unit when buying there
    sell_price: int  # what we get per unit when selling there
    trade_volume: int | None
    supply: str | None
    activity: str | None
    prices_at: datetime


class GoodPrices(BaseModel):
    good: str
    buy: list[GoodPriceView]  # where to buy: cheapest purchase price first
    sell: list[GoodPriceView]  # where to sell: highest sell price first


class ShipyardView(BaseModel):
    symbol: str
    shipyard: Shipyard  # the latest read; `ships` (prices, specs) from the last read that had them
    fetched_at: datetime  # the latest read (ship types)
    prices_at: datetime | None  # when the ships for sale were read; None if prices were never seen


class ShipPriceView(BaseModel):
    shipyard: str
    system: str
    ship_type: str
    purchase_price: int
    supply: str | None
    activity: str | None
    prices_at: datetime


class AgentView(BaseModel):
    agent: Agent
    fetched_at: datetime


class SchedulerView(BaseModel):
    queued: int
    queued_by_priority: dict[int, int]
    in_flight: int
    sent: int
    rate_limited: int
    oldest_wait_seconds: float
    paused_until: datetime | None
    pool_tokens: float


class Health(BaseModel):
    status: str  # "ok"
    dispatcher_actor_id: str | None
    actors: ActorCounts
    scheduler: SchedulerView | None  # None when HQ runs without a scheduler (tests)


class Accepted(BaseModel):
    ok: bool = True
