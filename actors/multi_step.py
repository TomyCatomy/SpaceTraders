"""
MultiStepSupplier: a supply line of several steps of ships. The first step's ships each acquire the good (mining,
buying, ...) and bring it to a meeting point; each later step's ships take it over there and carry it on; the last
step's ships hand it to the drop-off.

`MultiStepSupplierState` (kind `multi_step_supply`, a `SupplierState`, actors/supply.py):
- `steps`: a list of steps, each a list of `SupplyLegState` templates (one per ship). A first-step leg has an
  `acquire` template (an `AcquireState`: `MineGoodState`, `BuyGoodState`, ...); later legs only a `ship`.
- `meet`: where step i hands over to step i + 1 (one waypoint per gap). Missing ones default to where the step's
  first leg acquires (its `acquire.at`): a mining line meets at the asteroid.

One batch: the supplier fills in every leg (good, where it receives and gives, its neighbours' ships, the drop-off
for the last step), splits its cap `units` over the first step's acquisitions (by their ships' holds), and spawns
every leg at once (`Spawn(wait="any")`). Each leg does one batch and finishes.

**A leg** (`SupplyLegState`, kind `supply_leg`), one ship:
1. Get the good: `Call` its acquisition; or (later steps) fly to the meeting point `pickup`, orbit, nudge the givers
   and wait (`awaiting_nudge`, `poll`) while they transfer into its hold. It goes on once its hold is full, or once
   the supplier says every giver has finished (`givers_done`).
2. Pass it on: the last step `Call`s the drop-off with its ship. Other steps fly to `handoff`, orbit and push: read
   every ship (`FetchShips`, fresh) and transfer to the receiver in orbit there with the most room, nudging it;
   with none there, wait for a receiver's nudge (or `poll`). Done once it holds none of the good, or once the
   supplier says every receiver has finished (`receivers_gone`): what is left stays aboard (`left`).
The giving leg does the hand-over (as #24's miners did): the API wants both ships at the same waypoint, both in orbit
(4271) and room in the receiver (4217); a transfer refused for the receiver's position or hold is not a failure, the
giver reads the ships again.

**The supplier** wakes whenever a leg finishes. Once every leg of a step has finished it tells the next step's legs
(`givers_done`); once every leg of a step has finished it tells the previous step's legs (`receivers_gone`). It
reports `pipeline`: its cap less what was dropped off until the first step has finished, then what the first step
acquired less what was dropped off or left aboard finished legs. A `cut_supply` lowers the cap of the first step's
acquisitions still running (never below what they have). DONE when every leg has finished; FAILED (SupplyError) if
a leg failed and nothing was dropped off.

Crash safety: legs decide from their hold and the other ships as last read, never from counts: reconcile re-reads
the ship after a failed or lost orbit or transfer, so a transfer applied unseen shows as cargo. The supplier's
signals are `Supervisor.update` changes on the legs' saved states, sent again after a restart (`_signal` is
idempotent). Nudges are in memory only: a reloaded waiting leg looks at once.
"""
import asyncio
from datetime import timedelta
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import SerializeAsAny, field_validator, model_validator

from actors.fetch import FetchShipsState, FetchShipState
from actors.supply import (
    WAKE,
    AcquireState,
    DropOffState,
    SupplierState,
    SupplyError,
    free_room,
    load_state,
    see_cargo,
    see_ship,
)
from actors.travel import TravelState
from client.errors import TRANSFER_TARGET_CODES, error_code, is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.leases import ship_lease
from runtime.state import BaseState, Status, finished_sub, newly_finished_children, running_children
from runtime.writeback import note_cargo, note_response

DEFAULT_POLL = timedelta(minutes=2)  # a waiting leg looks again this often without a nudge


# --- signals (Supervisor.update changes) ---------------------------------------------------------------------------

def _wake(state: BaseState) -> None:
    if state.sub is None:
        state.awaiting_nudge = False
        state.busy_until = None


def givers_done(state: BaseState) -> None:
    """Every leg that gives to this one has finished: take what is aboard and go on. No-op on others."""
    if isinstance(state, SupplyLegState) and not state.finished and not state.givers_done:
        state.givers_done = True
        _wake(state)


def receivers_gone(state: BaseState) -> None:
    """Every leg this one gives to has finished: stop waiting for them. No-op on others."""
    if isinstance(state, SupplyLegState) and not state.finished and not state.receivers_gone:
        state.receivers_gone = True
        _wake(state)


def cut_leg(units: int):
    """Lower a running leg's acquisition cap to `units`."""
    def change(state: BaseState) -> None:
        if isinstance(state, SupplyLegState) and not state.finished and units < state.units:
            state.units = units
            if isinstance(state.sub, AcquireState) and not state.sub.finished:
                state.sub.units = min(state.sub.units, units)
    return change


def _nudge(ctx: StepContext, ships: list[str], parent_id: str | None) -> None:
    """Wake the running legs commanding `ships` of the same supplier. In memory only."""
    if ctx.supervisor is None:
        return
    for state in ctx.supervisor.running():
        if isinstance(state, SupplyLegState) and state.ship in ships and state.parent_id == parent_id:
            ctx.supervisor.nudge(state.actor_id)


# --- the leg ----------------------------------------------------------------------------------------------------------

class Stage(StrEnum):
    ACQUIRE = "ACQUIRE"
    RECEIVE = "RECEIVE"
    SEND = "SEND"


class LegPhase(StrEnum):
    START = "START"
    ACQUIRED = "ACQUIRED"
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    TRAVEL = "TRAVEL"
    ARRIVED = "ARRIVED"
    ORBIT = "ORBIT"
    WAIT = "WAIT"  # receiving, or giving with no receiver there: until a nudge, a signal or `poll`
    SHIPS = "SHIPS"  # giving: read every ship
    SAW_SHIPS = "SAW_SHIPS"
    TRANSFER = "TRANSFER"
    DROPPED = "DROPPED"


DIRECT = frozenset({LegPhase.ORBIT, LegPhase.WAIT, LegPhase.TRANSFER})


class SupplyLegState(BaseState):
    kind: Literal["supply_leg"] = "supply_leg"
    phase: LegPhase = LegPhase.START

    ship: str
    acquire: SerializeAsAny[AcquireState] | None = None  # first step: how it gets the good
    # Filled in by the supplier.
    good: str = ""
    units: int = 0  # first step: the acquisition's cap
    pickup: str | None = None  # later steps: where it receives
    givers: list[str] = []
    handoff: str | None = None  # all but the last step: where it gives
    receivers: list[str] = []
    dropoff: SerializeAsAny[DropOffState] | None = None  # the last step
    poll: timedelta = DEFAULT_POLL

    # Signals from the supplier.
    givers_done: bool = False
    receivers_gone: bool = False

    stage: Stage = Stage.ACQUIRE
    announced: bool = False  # receiving: nudged the givers since it got to the pickup
    # The ship, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}
    held: int = 0  # units of the good aboard
    look: bool = True  # giving: read the ships before waiting
    target: str | None = None  # the receiver chosen, and its room as read
    target_room: int = 0

    # Report (bookkeeping; a request whose response a crash lost is not counted).
    acquired: int = 0
    carried: int = 0  # units of the good aboard once it had it (acquired or received, plus what it held before)
    given: int = 0
    dropped: int = 0
    left: int = 0

    @field_validator("acquire", "dropoff", mode="before")
    @classmethod
    def _load(cls, value: Any) -> Any:
        return load_state(value)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}


def _place(s: SupplyLegState) -> str:
    return s.pickup if s.stage is Stage.RECEIVE else s.handoff


def _wait(s: SupplyLegState, ctx: StepContext) -> Outcome:
    s.busy_until = ctx.clock.now() + s.poll
    s.awaiting_nudge = True
    return LegPhase.WAIT


def _next(s: SupplyLegState, ctx: StepContext) -> Outcome:
    """What to do next, from the ship as last seen."""
    if s.stage is Stage.ACQUIRE:
        return Call(s.acquire.model_copy(update={"ship": s.ship, "good": s.good, "units": s.units}),
                    then=LegPhase.ACQUIRED)
    if s.stage is Stage.RECEIVE:
        if s.givers_done or (s.held > 0 and free_room(s) <= 0):
            s.stage, s.carried, s.look = Stage.SEND, s.held, True
        else:
            if s.location != s.pickup or s.nav_status == "IN_TRANSIT":
                return LegPhase.TRAVEL
            if s.nav_status != "IN_ORBIT":
                return LegPhase.ORBIT
            if not s.announced:
                _nudge(ctx, s.givers, s.parent_id)  # here, in orbit, with room
                s.announced = True
            return _wait(s, ctx)
    # SEND
    if s.held <= 0 or (s.dropoff is None and s.receivers_gone):
        s.left = max(0, s.held)
        return None
    if s.dropoff is not None:
        return Call(s.dropoff.model_copy(update={"ship": s.ship, "good": s.good}), then=LegPhase.DROPPED)
    if s.location != s.handoff or s.nav_status == "IN_TRANSIT":
        return LegPhase.TRAVEL
    if s.nav_status != "IN_ORBIT":
        return LegPhase.ORBIT
    if s.look:
        return LegPhase.SHIPS
    return _wait(s, ctx)


async def leg_start(s: SupplyLegState, ctx: StepContext) -> Outcome:
    s.stage = Stage.ACQUIRE if s.acquire is not None else Stage.RECEIVE
    if s.stage is Stage.ACQUIRE:
        return _next(s, ctx)
    return LegPhase.SHIP


async def leg_acquired(s: SupplyLegState, ctx: StepContext) -> Outcome:
    got = finished_sub(s, AcquireState)
    s.acquired = got.gained
    s.location, s.nav_status, s.cargo_capacity, s.cargo, s.held = (got.location, got.nav_status, got.cargo_capacity,
                                                                   dict(got.cargo), got.held)
    s.stage, s.carried, s.look = Stage.SEND, s.held, True
    return _next(s, ctx)


async def leg_fetch_ship(s: SupplyLegState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=LegPhase.SAW_SHIP)


async def leg_saw_ship(s: SupplyLegState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    s.look = True
    return _next(s, ctx)


async def leg_travel(s: SupplyLegState, ctx: StepContext) -> Outcome:
    s.announced = False
    return Call(TravelState(ship=s.ship, dest=_place(s), dock=False, use_cargo_fuel=False), then=LegPhase.ARRIVED)


async def leg_arrived(s: SupplyLegState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return LegPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def leg_orbit(s: SupplyLegState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _next(s, ctx)


async def leg_wait(s: SupplyLegState, ctx: StepContext) -> Outcome:
    if s.stage is Stage.RECEIVE:
        return LegPhase.SHIP  # nudged by a transfer, a signal, or `poll` passed: read the hold
    s.look = True
    return _next(s, ctx)


async def leg_fetch_ships(s: SupplyLegState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=LegPhase.SAW_SHIPS)


async def leg_saw_ships(s: SupplyLegState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    if s.ship in ships:
        see_ship(s, ships[s.ship])  # the same snapshot as the receivers'
    rooms = {}
    for symbol in s.receivers:
        other = ships.get(symbol)
        if other is None or other.nav.status != "IN_ORBIT" or other.nav.waypointSymbol != s.handoff:
            continue
        room = other.cargo.capacity - other.cargo.units
        if room > 0:
            rooms[symbol] = room
    s.look = False
    if rooms and s.held > 0 and s.location == s.handoff and s.nav_status == "IN_ORBIT":
        s.target = max(sorted(rooms), key=lambda r: rooms[r])
        s.target_room = rooms[s.target]
        return LegPhase.TRANSFER
    return _next(s, ctx)


async def leg_transfer(s: SupplyLegState, ctx: StepContext) -> Outcome:
    units = min(s.held, s.target_room)
    target = s.target
    s.target, s.target_room = None, 0
    try:
        result = await ctx.api.fleet.transfer(s.ship, s.good, units, target)
    except Exception as error:
        if error_code(error) not in TRANSFER_TARGET_CODES:
            raise
        s.look = True  # the receiver left, or has less room than read: read the ships again
        return _next(s, ctx)
    note_response(ctx, s.ship, result)
    note_cargo(ctx, target, result.targetCargo)
    see_cargo(s, result.cargo)
    s.given += units
    s.look = True  # another receiver may have room for the rest
    _nudge(ctx, [target], s.parent_id)
    return _next(s, ctx)


async def leg_dropped(s: SupplyLegState, ctx: StepContext) -> Outcome:
    drop = finished_sub(s, DropOffState)
    s.dropped += drop.dropped
    s.left = drop.cargo.get(s.good, 0)
    return None


class SupplyLeg(Actor[SupplyLegState]):
    State = SupplyLegState
    steps = {
        LegPhase.START: leg_start,
        LegPhase.ACQUIRED: leg_acquired,
        LegPhase.SHIP: leg_fetch_ship,
        LegPhase.SAW_SHIP: leg_saw_ship,
        LegPhase.TRAVEL: leg_travel,
        LegPhase.ARRIVED: leg_arrived,
        LegPhase.ORBIT: leg_orbit,
        LegPhase.WAIT: leg_wait,
        LegPhase.SHIPS: leg_fetch_ships,
        LegPhase.SAW_SHIPS: leg_saw_ships,
        LegPhase.TRANSFER: leg_transfer,
        LegPhase.DROPPED: leg_dropped,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: SupplyLegState, ctx: StepContext) -> None:
        """After an orbit, a transfer or a wait (applied unseen?): re-read the ship; a giver also the receivers."""
        if s.sub is None and s.phase in DIRECT:
            s.phase = LegPhase.SHIP

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)


# --- the supplier -----------------------------------------------------------------------------------------------------

class MultiPhase(StrEnum):
    SPAWN = "SPAWN"
    COLLECT = "COLLECT"


class MultiStepSupplierState(SupplierState):
    kind: Literal["multi_step_supply"] = "multi_step_supply"
    phase: MultiPhase = MultiPhase.SPAWN

    steps: list[list[SupplyLegState]]
    meet: list[str] = []  # where step i hands over to step i + 1
    poll: timedelta = DEFAULT_POLL

    # The batch: leg actor ids per step, the first step's caps, the legs' final reports.
    legs: list[list[str]] = []
    caps: dict[str, int] = {}
    done_legs: dict[str, SupplyLegState] = {}  # actor id -> final state
    signalled: list[str] = []  # "givers:<step>" / "receivers:<step>": signals already sent
    cut_pending: bool = False
    problems: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> "MultiStepSupplierState":
        if not self.steps or any(not step for step in self.steps):
            raise ValueError("a multi-step supplier needs at least one step, each with at least one leg")
        if any(leg.acquire is None for leg in self.steps[0]):
            raise ValueError("every first-step leg needs an `acquire`")
        if any(leg.acquire is not None for step in self.steps[1:] for leg in step):
            raise ValueError("only first-step legs acquire")
        ships = self.ships()
        if len(set(ships)) != len(ships):
            raise ValueError(f"a ship is in two legs: {ships}")
        for i in range(len(self.meet), len(self.steps) - 1):
            first = self.steps[i][0]
            if i > 0 or first.acquire is None:
                raise ValueError(f"no meeting point between steps {i} and {i + 1}")
            self.meet.append(first.acquire.at)
        return self

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.ships()} if self.phase is MultiPhase.SPAWN else set()

    def ships(self) -> list[str]:
        return [leg.ship for step in self.steps for leg in step]

    def capacity(self, holds: dict[str, int]) -> int:
        return min(sum(holds.get(leg.ship, 0) for leg in step) for step in self.steps)

    def cut(self, units: int) -> None:
        self.units = units
        self.cut_pending = True
        if not self._first_done():
            self.pipeline = min(self.pipeline, max(0, units - self.dropped))
        if self.phase is MultiPhase.COLLECT:
            self.busy_until = WAKE  # forward it to the legs now

    def _first_done(self) -> bool:
        return bool(self.legs) and all(leg in self.done_legs for leg in self.legs[0])


def _shares(units: int, holds: list[int]) -> list[int]:
    """`units` split over legs in proportion to their holds (as even as possible without holds)."""
    weights = holds if sum(holds) > 0 else [1] * len(holds)
    total = sum(weights)
    shares = [units * w // total for w in weights]
    for i in sorted(range(len(shares)), key=lambda i: -weights[i])[:units - sum(shares)]:
        shares[i] += 1
    return shares


def _report(s: MultiStepSupplierState) -> None:
    done = list(s.done_legs.values())
    s.dropped = sum(leg.dropped for leg in done)
    s.left = sum(leg.left if leg.status is Status.DONE else leg.held for leg in done)  # aboard, going nowhere
    s.acquired = sum(s.done_legs[leg].acquired for leg in s.legs[0] if leg in s.done_legs)
    if s._first_done():
        carried = sum(s.done_legs[leg].carried for leg in s.legs[0])
        s.pipeline = max(0, carried - s.dropped - s.left)
    else:
        s.pipeline = max(0, s.units - s.dropped - s.left)


async def multi_spawn(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
    if s.dropoff is None:
        raise SupplyError("no drop-off: the consumer sets one on every batch")
    s.pipeline = s.units
    holds = [s.holds.get(leg.ship, 0) for leg in s.steps[0]]
    shares = _shares(s.units, holds)
    built: list[list[SupplyLegState]] = []
    last = len(s.steps) - 1
    for i, step in enumerate(s.steps):
        built.append([])
        for j, template in enumerate(step):
            leg = template.model_copy(deep=True, update={
                "actor_id": uuid4().hex,
                "good": s.good,
                "poll": s.poll,
                "pickup": s.meet[i - 1] if i > 0 else None,
                "givers": [g.ship for g in s.steps[i - 1]] if i > 0 else [],
                "handoff": s.meet[i] if i < last else None,
                "receivers": [r.ship for r in s.steps[i + 1]] if i < last else [],
                "dropoff": s.dropoff if i == last else None,
                "units": shares[j] if i == 0 else 0,
            })
            built[-1].append(leg)
    s.legs = [[leg.actor_id for leg in step] for step in built]
    s.caps = {leg.actor_id: leg.units for leg in built[0]}
    return Spawn([leg for step in built for leg in step], then=MultiPhase.COLLECT, wait="any")


async def multi_collect(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
    for leg in newly_finished_children(s, SupplyLegState, allow_failed=True):
        s.done_legs[leg.actor_id] = leg
        if leg.status is not Status.DONE:
            s.problems.append(f"{leg.ship}: {leg.last_error or leg.status.value}")
    _report(s)
    signals = []
    for i, step in enumerate(s.legs):
        if all(leg in s.done_legs for leg in step):
            if i + 1 < len(s.legs) and f"givers:{i + 1}" not in s.signalled:
                s.signalled.append(f"givers:{i + 1}")
                signals += [(leg, givers_done) for leg in s.legs[i + 1] if leg not in s.done_legs]
            if i > 0 and f"receivers:{i - 1}" not in s.signalled:
                s.signalled.append(f"receivers:{i - 1}")
                signals += [(leg, receivers_gone) for leg in s.legs[i - 1] if leg not in s.done_legs]
    if s.cut_pending:
        s.cut_pending = False
        signals += _cuts(s, ctx)
    if signals:
        await asyncio.gather(*(ctx.supervisor.update(leg, change) for leg, change in signals))
    if running_children(s):
        return MultiPhase.COLLECT
    if s.problems and s.dropped == 0:
        raise SupplyError("; ".join(s.problems))
    s.pipeline = 0
    return None


def _cuts(s: MultiStepSupplierState, ctx: StepContext) -> list:
    """Lower the running first-step legs' caps so that the step acquires at most `units` in all."""
    budget = s.units - sum(s.done_legs[leg].acquired for leg in s.legs[0] if leg in s.done_legs)
    running = [leg for leg in s.legs[0] if leg not in s.done_legs]
    gained = {}
    for leg in running:
        live = ctx.supervisor.get(leg)
        sub = getattr(live, "sub", None)
        gained[leg] = sub.gained if isinstance(sub, AcquireState) else getattr(live, "acquired", 0)
    budget -= sum(gained.values())
    out = []
    for leg in running:
        extra = max(0, min(s.caps[leg] - gained[leg], budget))
        budget -= extra
        cap = gained[leg] + extra
        if cap < s.caps[leg]:
            s.caps[leg] = cap
            out.append((leg, cut_leg(cap)))
    return out


class MultiStepSupplier(Actor[MultiStepSupplierState]):
    State = MultiStepSupplierState
    steps = {
        MultiPhase.SPAWN: multi_spawn,
        MultiPhase.COLLECT: multi_collect,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)
