"""Response models of the ship order routes (`GET /ships/orders`)."""
from pydantic import BaseModel

from runtime.state import Handed, Then


class OrderedShip(BaseModel):
    symbol: str
    ship_type: str
    shipyard: str
    price: int | None
    estimated: bool  # the purchase response was lost: `price` is the last quote
    then: Then | None  # what it is for (None: the dispatcher's, like any new ship)
    released: bool  # the order no longer holds it: the dispatcher does, while handing it over
    handed: Handed | None  # where it went, once settled


class OrderView(BaseModel):
    actor_id: str
    status: str
    phase: str
    paused: bool
    order: dict[str, int]  # ship type -> how many (with fleet_target: how many the fleet should have)
    fleet_target: bool
    system: str | None
    shipyard: str | None
    ship: str | None  # the presence ship
    credit_reserve: int
    max_unit_price: int | None
    max_total_price: int | None
    spent: int
    skipped: dict[str, str]  # ship type -> why no (more) ships of it are bought
    then: Then | list[Then] | None
    handing: list[str]  # bought ships whose handover is not settled yet
    bought: list[OrderedShip]
    last_error: str | None
