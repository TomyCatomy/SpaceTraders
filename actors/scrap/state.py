"""ScrapShip's state."""
from enum import StrEnum
from typing import Literal

from runtime.leases import ship_lease
from runtime.state import BaseState


class ScrapPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SOLD = "SOLD"
    CHOOSE = "CHOOSE"
    ARRIVED = "ARRIVED"
    QUOTE = "QUOTE"
    SCRAP = "SCRAP"
    GONE = "GONE"


class NoShipyard(Exception):
    """The ship's system has no waypoint with a shipyard."""


class ScrapShipState(BaseState):
    kind: Literal["scrap_ship"] = "scrap_ship"
    phase: ScrapPhase = ScrapPhase.SHIP

    ship: str
    system: str | None = None
    location: str | None = None
    holds_goods: bool = False  # something besides FUEL aboard
    sale_tried: bool = False  # the hold is sold at most once
    waypoint: str | None = None  # the shipyard
    value: int | None = None  # what the scrapping pays (quoted, then paid)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}
