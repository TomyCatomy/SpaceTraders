"""
Station: a trip whose ship is handed over when it ends (the `station` job with `then`).

The actor `Call`s a TravelTo to the waypoint, then holds the ship only to have it handed over (`ship_handovers`,
runtime/state/hooks.py) as `then` says: to a job, or held for the operator. The dispatcher does the handover
(actors/dispatcher/handover.py, as for bought ships): it records it and holds the ship, the actor stops claiming it
(`hand_over`), the receiver gets it, and the actor learns where it went and ends DONE. The ship is never idle in
between, so the dispatcher gives it no default job. A trip that fails ends as any failed job (no handover).
"""
from enum import StrEnum
from typing import Any, Literal

from actors.jump import system_of
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Handed, ShipHandover, Then, finished_sub


class StationPhase(StrEnum):
    TRAVEL = "TRAVEL"
    HAND = "HAND"  # there: wait (for a nudge) until the dispatcher has handed the ship over


class StationState(BaseState):
    kind: Literal["station"] = "station"
    phase: StationPhase = StationPhase.TRAVEL

    ship: str
    dest: str
    dock: bool = True
    allow_jump: bool = False
    via: list[str] = []  # with allow_jump: the gates to jump to in turn (TravelTo `via`); []: one jump
    then: Then
    info: dict[str, Any]  # the ship as the dispatcher saw it (ShipInfo JSON); its waypoint becomes `dest` on arrival

    arrived: bool = False  # the trip has ended: the ship waits to be handed over
    released: bool = False  # no longer claimed: the dispatcher holds it while handing it over
    handed: Handed | None = None  # where it went, once settled

    def claims(self) -> set[str]:
        return set() if self.released else {ship_lease(self.ship)}

    def parked(self) -> str | None:
        return f"{self.ship} at {self.dest} waiting for its handover" if self.arrived and self.handed is None else None

    def ship_handovers(self) -> list[ShipHandover]:
        if not self.arrived or self.released:
            return []
        return [ShipHandover(ship=self.ship, then=self.then, info=self.info)]

    def hand_over(self, ship: str, handed: Handed | None) -> None:
        if ship == self.ship:
            self.released = True
            self.handed = handed or self.handed

    def planned_handovers(self) -> list[Then]:
        return [self.then]


async def travel(s: StationState, ctx: StepContext) -> Outcome:
    return Call(TravelState(ship=s.ship, dest=s.dest, dock=s.dock, allow_jump=s.allow_jump,
                            via=s.via), then=StationPhase.HAND)


async def hand(s: StationState, ctx: StepContext) -> Outcome:
    """Arrived (the first time here): offer the ship; then wait until the dispatcher has settled where it went."""
    if not s.arrived:
        finished_sub(s, TravelState)
        s.arrived = True
        s.info = {**s.info, "system": system_of(s.dest), "waypoint": s.dest,
                  "nav_status": "DOCKED" if s.dock else "IN_ORBIT"}
    if s.handed is None:
        s.awaiting_nudge = True
        return StationPhase.HAND
    return None


class Station(Actor[StationState]):
    State = StationState
    steps = {StationPhase.TRAVEL: travel, StationPhase.HAND: hand}
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)
