"""The cached game data HQ answers with, as the script's own types (the fields it reads)."""
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class Trait(BaseModel):
    symbol: str


class Waypoint(BaseModel):
    symbol: str
    type: str
    x: int
    y: int
    traits: list[Trait] = []
    isUnderConstruction: bool | None = Field(None, validation_alias="under_construction")

    @field_validator("traits", mode="before")
    @classmethod
    def _by_symbol(cls, value: Any) -> Any:
        return [{"symbol": t} if isinstance(t, str) else t for t in value]


class Material(BaseModel):
    good: str
    required: int
    fulfilled: int


class Construction(BaseModel):
    is_complete: bool
    materials: list[Material]


class SupplyChain(BaseModel):
    exportToImportMap: dict[str, list[str]] = {}

    def inputs(self, good: str) -> list[str]:
        return list(self.exportToImportMap.get(good, []))


class TradeGood(BaseModel):
    symbol: str
    supply: str | None = None
    activity: str | None = None
    purchasePrice: int | None = None


class Listed(BaseModel):
    symbol: str


class Market(BaseModel):
    symbol: str
    imports: list[Listed] = []
    exports: list[Listed] = []
    exchange: list[Listed] = []
    tradeGoods: list[TradeGood] | None = None

    def listing(self, good: str) -> str | None:
        """How the market lists `good` (the last list that holds it, as the cache records it)."""
        found = None
        for name, items in (("EXPORT", self.exports), ("IMPORT", self.imports), ("EXCHANGE", self.exchange)):
            found = name if any(i.symbol == good for i in items) else found
        return found


class Survey(BaseModel):
    signature: str = ""
    waypoint: str
    deposits: list[str]


class Price(BaseModel):
    market: str
    good: str
    listing: str = ""
    purchase_price: int
    sell_price: int | None = None
    supply: str | None = None
    listing: str | None = None


class Delivery(BaseModel):
    tradeSymbol: str
    unitsRequired: int
    unitsFulfilled: int


class Payment(BaseModel):
    onAccepted: int
    onFulfilled: int


class Terms(BaseModel):
    payment: Payment
    deliver: list[Delivery] | None = None


class Contract(BaseModel):
    accepted: bool
    fulfilled: bool
    terms: Terms


class Outcome(BaseModel):
    kind: str
    status: str | None = None
    actual: int | None = None
    finished_at: datetime | None = None


class TradeRound(BaseModel):
    """A trade round of the opportunity log: one ship, from choosing the route to the last sale."""
    ship: str | None = None
    started_at: datetime
    finished_at: datetime | None = None
    actual: int | None = None
    expected: int | None = None  # what the plan said it would make
    inputs: str | None = None  # JSON: good, buy_market, sell_market
