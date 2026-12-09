"""What the reader's queries return."""
from dataclasses import dataclass
from datetime import datetime
from typing import Generic

from pydantic import BaseModel, computed_field

from models.fleet.survey import Survey
from models.systems.market import Market
from models.systems.shipyard import Shipyard
from runtime.cache.keys import T


@dataclass(frozen=True)
class Cached(Generic[T]):
    value: T
    fetched_at: datetime


@dataclass(frozen=True)
class MarketView:
    """A market as best known: the latest read, with the last known trade goods if that read had none."""
    market: Market
    fetched_at: datetime  # the latest read (listings)
    prices_at: datetime | None  # the read the trade goods come from; None if prices were never seen


@dataclass(frozen=True)
class ShipyardView:
    """A shipyard as best known: the latest read, with the last known `ships` (prices, specs) if that read had none."""
    shipyard: Shipyard
    fetched_at: datetime  # the latest read (ship types)
    prices_at: datetime | None  # the read `ships` come from; None if prices were never seen


@dataclass(frozen=True)
class ShipPrice:
    shipyard: str
    system: str
    ship_type: str
    purchase_price: int
    supply: str | None
    activity: str | None
    prices_at: datetime


@dataclass(frozen=True)
class GoodPrice:
    market: str
    system: str
    good: str
    listing: str  # EXPORT / IMPORT / EXCHANGE
    purchase_price: int  # what we pay per unit when buying there
    sell_price: int  # what we get per unit when selling there
    trade_volume: int | None
    supply: str | None
    activity: str | None
    prices_at: datetime  # the older of purchase_at and sell_at
    purchase_at: datetime | None = None  # when purchase_price was seen (a full read or one of our purchases)
    sell_at: datetime | None = None  # when sell_price was seen (a full read or one of our sales)


SIZE_RANK = {"SMALL": 1, "MODERATE": 2, "LARGE": 3}  # more extractions before a larger survey is exhausted


def system_of(waypoint: str) -> str:
    """The system of a waypoint symbol: "X1-DG43-B7" -> "X1-DG43"."""
    return "-".join(waypoint.split("-")[:2])


@dataclass(frozen=True)
class SurveyView:
    """A cached survey. `survey.to_api()` is the exact object to send back when extracting with it."""
    survey: Survey
    waypoint: str
    system: str
    size: str
    expiration: datetime
    deposits: list[str]  # deposit symbols, repeats included
    created_at: datetime

    @property
    def signature(self) -> str:
        return self.survey.signature

    def count(self, good: str) -> int:
        return self.deposits.count(good)

    def share(self, good: str) -> float:
        """Fraction of the deposits that are `good`: its chance per extraction with this survey."""
        return self.deposits.count(good) / len(self.deposits) if self.deposits else 0.0


@dataclass(frozen=True)
class WaypointYield:
    """How much of one good the valid cached surveys of a waypoint promise (`CacheReader.waypoint_yield`)."""
    waypoint: str
    system: str
    good: str
    surveys: int  # valid surveys with at least one deposit of the good
    deposits: int  # deposits of the good over those surveys
    best_share: float  # the highest fraction of the good in one survey
    best_signature: str  # that survey (ties: larger, then later expiration)
    score: float  # sum over those surveys of share x size rank (SMALL 1, MODERATE 2, LARGE 3): expected yield


def survey_rank(view: SurveyView, good: str | None) -> tuple:
    """Sort key, best first: share of `good` (if given), then size, then the latest expiration, then signature."""
    share = view.share(good) if good is not None else 0.0
    return (-share, -SIZE_RANK.get(view.size, 0), -view.expiration.timestamp(), view.signature)


class FirstRead(BaseModel):
    """How far a system's first full read is: its marketplaces with prices, its shipyards with ship prices (both seen
    only while a ship of ours is there). `complete` once nothing is left unread."""
    markets: int
    markets_priced: int
    shipyards: int
    shipyards_priced: int
    unread_markets: list[str]
    unread_shipyards: list[str]

    @computed_field
    @property
    def complete(self) -> bool:
        return not self.unread_markets and not self.unread_shipyards
