"""The stand-by states: a ship waiting at a meeting point to give (Offer) or receive (Receive) cargo."""
from enum import StrEnum
from typing import Literal

from actors.cyclical import ConditionState
from actors.supply import free_room


class StandPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    WAIT = "WAIT"  # ready: until the supplier writes the hold, releases it, or it is asked to stop


class StandByState(ConditionState):
    """
    A ship at the meeting point `at`, in orbit, while the supplier moves cargo into or out of it. Flies there and
    orbits if needed, nudges the `supplier` once ready, then waits (`awaiting_nudge`).
    """
    phase: StandPhase = StandPhase.SHIP

    good: str = ""
    at: str = ""
    supplier: str | None = None  # actor id to nudge once ready
    released: bool = False  # set by the supplier: no more transfers will come
    burn: bool = False  # its trips may fly BURN hops (TravelState.allow_burn)
    time_value: float | None = None  # its trips' value of time, credits/s (TravelState.time_value)
    drift_escape: bool = False  # its trip to `at` may keep only the fuel to DRIFT out (TravelState.drift_escape)

    ready: bool = False  # at `at`, in orbit, waiting: the supplier may transfer
    # The ship, as last seen (or as the supplier wrote it after a transfer).
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}
    held: int = 0

    def over(self) -> bool:
        raise NotImplementedError

    def parked(self) -> str | None:
        """Ready at the meeting point and waiting for the supplier: by design (the supplier is stalled, if anyone)."""
        if self.phase is StandPhase.WAIT and self.ready and not self.finished:
            return f"{self.ship} standing by at {self.at} for its supplier"
        return None

    def is_fulfilled(self) -> bool:
        """Its `fulfilled` once over (a start condition's answer)."""
        return False


class OfferState(StandByState):
    """A giver: done once it holds none of the good, or once released (what is left stays aboard)."""
    kind: Literal["offer_cargo"] = "offer_cargo"

    def over(self) -> bool:
        return self.held <= 0 or self.released or self.stop_requested


class ReceiveState(StandByState):
    """A receiver's start condition: fulfilled once its hold is full and it has the good, or once released (every
    giver has finished) holding some of it; unfulfilled if released empty or asked to stop."""
    kind: Literal["receive_cargo"] = "receive_cargo"

    def over(self) -> bool:
        return self.stop_requested or self.released or (self.held > 0 and free_room(self) <= 0)

    def is_fulfilled(self) -> bool:
        return not self.stop_requested and self.held > 0
