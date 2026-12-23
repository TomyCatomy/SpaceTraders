"""Response models of the HQ API (request bodies reuse the domain models: DispatcherPolicy, Command)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel

from hq.stalled_schemas import StalledCounts
from hq.usage_schemas import SchedulerView
from models.agents.agent import Agent
from models.systems.market import Market
from models.systems.shipyard import Shipyard
from runtime.stalled import parked_note
from runtime.state import state_from_dict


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
    parked: str | None = None  # what it waits for by design
    state: dict[str, Any]

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> "ActorView":
        fields = {name: state[name] for name in cls.model_fields if name != "state" and name in state}
        return cls(**fields, parked=parked_note(state_from_dict(state)), state=state)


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


class Health(BaseModel):
    status: str  # "ok"
    dispatcher_actor_id: str | None
    actors: ActorCounts
    scheduler: SchedulerView | None  # None when HQ runs without a scheduler (tests)
    stalled: StalledCounts | None = None  # GET /actors/stalled at its default minutes, as counts


class Accepted(BaseModel):
    ok: bool = True
