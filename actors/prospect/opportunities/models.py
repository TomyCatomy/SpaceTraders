"""What the opportunity views return (pydantic, served by HQ as is)."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from actors.prospect.score import ShipSpec
from actors.trade import TradePlan


class Assumptions(BaseModel):
    """What the estimates assume, so that a number can be judged."""
    ship: ShipSpec  # trade routes: hold, engine speed and tank of the ship that would fly them
    ship_from: str | None  # the cached ship of ours the spec comes from (None: ShipSpec's defaults or the query's)
    jump_cooldown: int  # seconds per jump, counted as time (the latest observed, else DEFAULT_JUMP_COOLDOWN)
    max_jumps: int  # longest gate path priced between two systems
    max_age_seconds: float | None  # prices older than this were left out (None: any age)
    notes: list[str] = []  # the models behind the numbers, in a sentence each


class TradeProspect(BaseModel):
    kind: Literal["intra", "inter"]  # within one system, or between two through gates
    buy_system: str
    sell_system: str
    jumps: int  # gate jumps on the way from the buy market to the sell market (0: intra)
    description: str
    credits_per_trip: int  # one round trip's profit: the leg's less the return leg's fuel and ANTIMATTER
    leg_profit: int  # buy -> sell only: the plan's profit (net of fuel, ANTIMATTER and our price impact)
    return_cost: int  # fuel and ANTIMATTER of the way back, sell -> buy
    trip_seconds: int  # = cycle_seconds
    leg_seconds: int  # buy -> sell (cooldowns and per-stop overhead included)
    return_seconds: int  # sell -> buy (the return jump's cooldown included)
    cycle_seconds: int  # leg + return; the one-off trip to the buy market is in reach_seconds, not here
    credits_per_hour: float  # credits_per_trip over cycle_seconds: what the route earns repeated
    oldest_price_at: datetime  # the older of the two quotes used
    data_age_seconds: float
    plan: TradePlan
    # With a `ship` (GET /prospects/trade?ship=): the one-off trip from its cached position to the buy market
    reach_seconds: int | None = None  # None: no ship asked for, or no flight there (no link between the systems)
    reach_cost: int | None = None  # fuel and ANTIMATTER of that trip, credits
    first_cycle_per_hour: float | None = None  # credits_per_trip over reach_seconds + cycle_seconds


class SpotGood(BaseModel):
    good: str
    sell_price: int | None  # None: listed, no price known (no ship of ours was there)
    trade_volume: int | None
    prices_at: datetime | None


class SpotMarket(BaseModel):
    """A market within SELL_HERE_DISTANCE of a site (0: co-located), with what it buys of the site's yield."""
    market: str
    distance: float
    goods: list[SpotGood]


class DroneOffer(BaseModel):
    """The nearest known seller of an extractor ship type suited to the site."""
    ship_type: str
    shipyard: str
    system: str
    price: int | None  # None: the yard lists the type, no price known
    distance: float | None  # from the site (None: another system)
    prices_at: datetime | None


class ExtractionProspect(BaseModel):
    waypoint: str
    system: str
    type: str  # ASTEROID..., GAS_GIANT
    mode: str  # MINE / SIPHON
    value_known: bool  # False: an asteroid without valid surveys (survey it first), values unknown
    surveys: int
    values: dict[str, float]  # good -> net value per unit hauled to the best market (rank.good_values)
    here_values: dict[str, float]  # good -> best sell price at the spot markets (sold on the spot, no haul)
    markets_here: list[SpotMarket]  # nearest first
    units_per_hour: float  # units one drone keeps per hour (credits: credits_per_hour and its siblings)
    rate_source: Literal["measured", "fleet", "default"]  # our extraction there, our drone's mounts, or defaults
    source: Literal["measured", "model"]  # measured: our own extraction's rate or earnings there; else the model
    measured_credits_per_hour: float | None = None  # net per hour per drone of ours at the site (ledger), if any
    credits_per_hour: float | None  # one drone, sold by transports (net of hauling and of its own sale impact)
    here_credits_per_hour: float | None  # one drone selling on the spot (None: no market there)
    best_credits_per_hour: float | None
    drone: DroneOffer | None
    payback_hours: float | None  # the drone's price over best_credits_per_hour
    description: str
    oldest_price_at: datetime | None  # the oldest price the values rest on
    data_age_seconds: float | None


class YardPrice(BaseModel):
    shipyard: str
    system: str
    price: int
    prices_at: datetime
    ratio_to_median: float
    outlier: Literal["high", "low"] | None  # > factor x the median, or < the median / factor


class ShipTypePrices(BaseModel):
    ship_type: str
    yards: list[YardPrice]  # cheapest first
    cheapest: YardPrice
    median: float
    spread: float  # the dearest over the cheapest
    outliers: int
    oldest_price_at: datetime


class Opportunity(BaseModel):
    """One entry of the ranked list of every kind (GET /prospects)."""
    kind: Literal["trade", "extraction", "ships"]
    systems: list[str]
    ref: str  # trade: "GOOD BUY->SELL"; extraction: the site; ships: the ship type
    description: str
    credits_per_hour: float | None  # None: ships (a saving, not a rate) and sites of unknown value
    credits_per_trip: int | None = None  # trade: the plan's profit; ships: the saving over the median yard
    trip_seconds: int | None = None
    first_cycle_per_hour: float | None = None  # trade, with a ship: see TradeProspect
    oldest_price_at: datetime | None
    data_age_seconds: float | None


class TradeList(BaseModel):
    assumptions: Assumptions
    routes: list[TradeProspect]


class ExtractionList(BaseModel):
    assumptions: Assumptions
    sites: list[ExtractionProspect]


class ShipList(BaseModel):
    outlier_factor: float
    ship_types: list[ShipTypePrices]


class ProspectList(BaseModel):
    assumptions: Assumptions
    opportunities: list[Opportunity]
