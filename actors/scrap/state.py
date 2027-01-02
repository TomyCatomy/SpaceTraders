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
    HOME_GATE = "HOME_GATE"  # our gate, seen under construction, read again
    LINKS = "LINKS"  # the search: read the next gate's connections, or start on the next level
    SAW_LINKS = "SAW_LINKS"
    SEEK = "SEEK"  # read the next system's waypoints
    SAW_SYSTEM = "SAW_SYSTEM"
    ARRIVED = "ARRIVED"
    QUOTE = "QUOTE"
    SCRAP = "SCRAP"
    GONE = "GONE"


class NoShipyard(Exception):
    """No shipyard in the ship's system, nor in one it can reach through built gates."""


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

    # The search for a shipyard in another system (search.py): breadth first, level by level.
    paths: dict[str, list[str]] = {}  # each system found -> the gates to jump to in turn to get there
    gates: dict[str, str] = {}  # system -> its gate
    expand: list[str] = []  # built systems of the last level whose gate connections are still unread
    todo: list[str] = []  # systems of this level still to look at
    depth: int = 0  # jumps to the systems of `todo`

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}
