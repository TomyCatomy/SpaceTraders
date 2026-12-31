"""The operation, site and actor commands the script sends (the bodies of HQ's `/operations` and `/actors`)."""
from typing import Any, Literal

from pydantic import BaseModel


class SlotEntry(BaseModel):
    """A ship of ours in a role, at a `site` where the role has one (`mode`: a new extraction site's)."""
    ship: str
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None


class BuyDetail(BaseModel):
    type: str
    count: int = 1
    shipyard: str | None = None  # None: the cheapest known yard
    delivery: bool = False  # rank yards by price plus the way to `deliver_to`
    deliver_to: str | None = None  # where the ship is brought (through the gates if need be)


class BuyEntry(BaseModel):
    buy: BuyDetail


class StartOperation(BaseModel):
    kind: str
    ships: dict[str, list[str | SlotEntry | BuyEntry]] = {}
    params: dict[str, Any] = {}
    labels: list[str] = []
    take: bool = False  # ships working in another operation's live role are taken out of it first


class AddMembers(BaseModel):
    operation_id: str
    ships: list[str] = []
    buy: list[BuyDetail] = []
    role: str | None = None
    site: str | None = None
    mode: Literal["MINE", "SIPHON"] | None = None
    drift: bool | None = None


class RemoveMembers(BaseModel):
    operation_id: str
    ships: list[str]
    release: bool = False
    finish_task: bool = False  # a ship in the middle of a task ends it first


class MoveMembers(BaseModel):
    operation_id: str
    to: str
    ships: list[str]


class StopOperation(BaseModel):
    operation_id: str
    release: bool = False


class UpdateOperation(BaseModel):
    operation_id: str
    labels: list[str] | None = None
    params: dict[str, Any] | None = None


class SetExtractionSale(BaseModel):
    """A change to a running extraction's `site`: only what is given is sent."""
    actor_id: str
    site: str
    sale: str | None = None
    keep: list[str] | None = None
    jettison: list[str] | None = None
    goods: dict[str, str | None] | None = None
    backup: dict[str, str | None] | None = None
    prefer_goods: list[str] | None = None


class StartActor(BaseModel):
    state: dict[str, Any]  # an actor state as JSON, with its `kind`


class ScrapShip(BaseModel):
    """Sell a ship for good: it goes to a shipyard and is scrapped."""
    ship: str


class BuyShips(BaseModel):
    """`POST /ships/buy`: HQ picks the yard (price plus the way to `deliver_to`) and brings each ship there."""
    ship_type: str
    count: int = 1
    delivery: bool = False
    deliver_to: str | None = None
    max_price: int | None = None
    then: list[dict[str, Any]] | None = None  # what each ship bought is for, in purchase order
    max_jumps: int | None = None  # how far the yard may be; None: HQ's default (3)


class SetTradingSettings(BaseModel):
    min_stop_profit: int
