"""Journey: a trip to another system: TravelTo our gate, JumpTo the destination system's gate (or each gate of `via`
in turn: several jumps), TravelTo on."""
from datetime import datetime
from enum import StrEnum
from typing import Any, ClassVar, Literal

from actors.fetch import FetchJumpGateState, FetchShipState, FetchWaypointsState
from actors.jump import JumpState, system_of
from actors.sequence import SequenceBase, sequence_done_step, sequence_next
from actors.travel.state import STATIC_MAX_AGE, WAYPOINTS_MAX_AGE, NoRouteError, TravelState
from client.errors import is_permanent_error
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, finished_sub


class JourneyPhase(StrEnum):
    SHIP = "SHIP"  # read the ship, unless the system is given
    SAW_SHIP = "SAW_SHIP"
    SAW_WAYPOINTS = "SAW_WAYPOINTS"  # find our gate
    SAW_GATE = "SAW_GATE"  # find its connection into the destination system
    LEG = "LEG"  # the sequence's NEXT
    LEG_DONE = "LEG_DONE"  # the sequence's DONE


class JourneyState(SequenceBase):
    NEXT_PHASE: ClassVar[str] = JourneyPhase.LEG
    DONE_PHASE: ClassVar[str] = JourneyPhase.LEG_DONE
    KEEP_RESULTS: ClassVar[bool] = False

    kind: Literal["journey"] = "journey"
    phase: JourneyPhase = JourneyPhase.SHIP

    ship: str
    dest: str  # a waypoint in another system, reachable with one jump from the ship's system
    dock: bool = True
    trip: dict[str, Any] = {}  # TravelState options of both in-system legs (allow_burn, time_value, ...)
    system: str | None = None  # where the ship starts; None: read the ship
    via: list[str] = []  # the gates to jump to, in order (the last in dest's system); []: one jump, found here

    gate: str | None = None  # our gate
    dest_gate: str | None = None  # the connected gate in the destination's system
    legs: list[tuple[str, str]] = []  # ("travel" | "jump", waypoint), run in order

    # What the legs showed.
    fuel: int | None = None
    antimatter: int | None = None  # credits the jump cost
    cooldown_until: datetime | None = None

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def step_count(self) -> int:
        return len(self.legs)

    def build_step(self, index: int) -> BaseState:
        kind, waypoint = self.legs[index]
        if kind == "jump":
            return JumpState(ship=self.ship, gate=waypoint)
        last = index == len(self.legs) - 1
        return TravelState(ship=self.ship, dest=waypoint, dock=self.dock and last, jumps_next=not last, **self.trip)

    def step_done(self, done: BaseState) -> None:
        if isinstance(done, JumpState):
            self.antimatter, self.cooldown_until = done.antimatter, done.cooldown_until
        elif done.fuel is not None:
            self.fuel = done.fuel


async def fetch_ship(s: JourneyState, ctx: StepContext) -> Outcome:
    if s.system is not None:
        return _waypoints(s)
    return Call(FetchShipState(ship=s.ship), then=JourneyPhase.SAW_SHIP)


async def saw_ship(s: JourneyState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    s.system = ship.nav.systemSymbol
    return _waypoints(s)


def _waypoints(s: JourneyState) -> Outcome:
    if system_of(s.dest) == s.system:  # in the destination's system already
        s.legs = [("travel", s.dest)]
        return JourneyPhase.LEG
    return Call(FetchWaypointsState(system=s.system, max_age=WAYPOINTS_MAX_AGE), then=JourneyPhase.SAW_WAYPOINTS)


async def saw_waypoints(s: JourneyState, ctx: StepContext) -> Outcome:
    gate = next((w for w in finished_sub(s, FetchWaypointsState).result if w.type == "JUMP_GATE"), None)
    if gate is None:
        raise NoRouteError(f"{s.system} has no jump gate")
    s.gate = gate.symbol
    if s.via:  # a path of several jumps, planned by the caller (actors/jump `jump_path`)
        s.legs = [("travel", s.gate), *(("jump", g) for g in s.via), ("travel", s.dest)]
        return JourneyPhase.LEG
    return Call(FetchJumpGateState(system=s.system, waypoint=s.gate, max_age=STATIC_MAX_AGE),
                then=JourneyPhase.SAW_GATE)


async def saw_gate(s: JourneyState, ctx: StepContext) -> Outcome:
    connections = finished_sub(s, FetchJumpGateState).result.connections
    s.dest_gate = next((g for g in connections if system_of(g) == system_of(s.dest)), None)
    if s.dest_gate is None:
        raise NoRouteError(f"{s.gate} does not connect to {system_of(s.dest)} (one jump only): {connections}")
    s.legs = [("travel", s.gate), ("jump", s.dest_gate), ("travel", s.dest)]
    return JourneyPhase.LEG


class Journey(Actor[JourneyState]):
    State = JourneyState
    steps = {
        JourneyPhase.SHIP: fetch_ship,
        JourneyPhase.SAW_SHIP: saw_ship,
        JourneyPhase.SAW_WAYPOINTS: saw_waypoints,
        JourneyPhase.SAW_GATE: saw_gate,
        JourneyPhase.LEG: sequence_next,
        JourneyPhase.LEG_DONE: sequence_done_step,
    }

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, NoRouteError) or is_permanent_error(error)
