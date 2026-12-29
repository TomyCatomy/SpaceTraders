"""JumpTo's state."""
from datetime import datetime
from enum import StrEnum
from typing import Literal

from runtime.leases import ship_lease
from runtime.state import BaseState


class JumpPhase(StrEnum):
    SHIP = "SHIP"  # read the ship (cached and written back)
    SAW_SHIP = "SAW_SHIP"  # there already, or wait for a landing / the cooldown, then orbit or jump
    CREDITS = "CREDITS"  # with a budget: read the credits, then ask it for the ANTIMATTER
    SAW_CREDITS = "SAW_CREDITS"  # granted: leave; else wait at the gate and read them again
    ORBIT = "ORBIT"
    JUMP = "JUMP"


class JumpState(BaseState):
    kind: Literal["jump"] = "jump"
    phase: JumpPhase = JumpPhase.SHIP

    ship: str
    gate: str  # the destination gate: connected to the gate the ship is at

    # The ship, as last seen.
    location: str | None = None
    nav_status: str | None = None
    hauls: bool = False  # it has a cargo hold: the claim says so (funding.py)

    fresh_ship: bool = False  # the next ship read asks the server (a step failed, or the cache left a doubt)
    fresh_credits: bool = False  # likewise the next credits read
    waiting: str | None = None  # why the budget holds the jump back

    # The jump, once made.
    jumped: bool = False  # False if the ship was found at `gate` (e.g. a jump whose response was lost)
    antimatter: int | None = None  # credits the jump cost
    cooldown_until: datetime | None = None  # the reactor cooldown it started: no jump or extraction before then

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}
