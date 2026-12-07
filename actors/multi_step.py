"""
MultiStepSupplier: a supply line of several steps of ships. The first step's ships each acquire the good (mining,
buying, ...) and bring it to a meeting point; the supplier moves it there into the next step's ships, which carry it
on; the last step's ships hand it to the drop-off.

`MultiStepSupplierState` (kind `multi_step_supply`, a `SupplierState`, actors/supply.py):
- `steps`: a list of steps, each a list of `CyclicalState` templates (actors/cyclical.py), one per ship. Every actor
  of the line is a cyclical actor. A first-step template's `task` holds its acquisition (an `AcquireState`:
  `MineGoodState`, `BuyGoodState`, ..., alone or in a `SequenceState`); `init`, `reset` and `terminate` are free.
- `meet`: where step i hands over to step i + 1 (one waypoint per gap). Missing ones default to where the step's
  first leg acquires: a mining line meets at the asteroid.

The supplier fills in each template (a leg): its task becomes a `SequenceState` of the template's task and the leg's
end: an `OfferState` (stand by at the meeting point until the supplier has taken the cargo) for all but the last
step, the drop-off (Y) for the last step. A later step's start condition is a `ReceiveState` (stand by at the
meeting point until the supplier has filled the hold, or until every giver has finished); a first step's is the
template's own (None: start at once). It splits its cap `units` over the first step's acquisitions (by their ships'
holds) and spawns one cyclical actor per ship (`Spawn(wait="any")`), with its own `prepare` flag (INIT on a
supplier's first batch).

**The hand-over is the supplier's**, never between the legs: a standing-by leg nudges the supplier once it is at the
meeting point in orbit (`ready`); the supplier, which waits for its children and for nudges, pairs a ready giver
holding the good with the ready receiver with the most room and transfers (one transfer per step), then writes both
holds into the legs' states (`Supervisor.update`) so that each sees whether it is done. The API wants both ships at
the same waypoint, both in orbit (4271) and room in the receiver (4217); a transfer refused for that makes both legs
read their ships again.

A batch with `prepare` TERMINATE (the consumer needs no more) spawns every template as is, so each ship runs only its
`terminate` part.

**Cycles**: a cyclical actor runs one cycle and ends; the supplier restarts a later step's leg (`prepare` RESET) when
it has finished its task while the step before still runs, so a hauler comes back for more. Once every leg of a step
has finished, the next step's waiting receivers are released (they go with what they hold, or end without their task
holding nothing); once every leg of a step has finished for good, the previous step's offers are released (what is
left stays aboard: `left`). It reports `pipeline`: its cap less what was dropped off or left until the first step
has finished, then what the first step had aboard after acquiring less what was dropped off or left. A
`cut_supply` lowers the cap of the first step's acquisitions not done yet (never below what they have). DONE when
every leg has finished; FAILED (SupplyError) if a leg failed and nothing was dropped off.

Crash safety: legs decide from their hold as last read or as the supplier wrote it from a transfer response, never
from counts; a reloaded leg (and one whose transfer failed) reads its ship again. A transfer lost to a crash or a
failure makes the supplier tell both legs to read their ships again. Releases are `Supervisor.update` changes on the
legs' saved states, sent again after a restart (idempotent). Nudges are in memory only: a reloaded leg reads its
ship and nudges again, and a reloaded supplier looks at once.
"""
import asyncio
from enum import StrEnum
from typing import Any, Callable, Literal
from uuid import uuid4

from pydantic import model_validator

from actors.cyclical import ConditionState, CyclicalState, Prepare
from actors.fetch import FetchShipState
from actors.sequence import SequenceState
from actors.supply import WAKE, AcquireState, DropOffState, SupplierState, SupplyError, free_room, see_ship
from actors.travel import TravelState
from client.errors import TRANSFER_TARGET_CODES, error_code, is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.leases import ship_lease
from runtime.parts import apply_to_parts, for_each_part, history, wake
from runtime.state import BaseState, Status, finished_sub, newly_finished_children, running_children
from runtime.writeback import note_cargo, note_response

# --- standing by at a meeting point -----------------------------------------------------------------------------------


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


def _stand_next(s: StandByState, ctx: StepContext) -> Outcome:
    if s.over():
        s.ready = False
        s.fulfilled = isinstance(s, ReceiveState) and not s.stop_requested and s.held > 0
        return None
    if s.location != s.at or s.nav_status == "IN_TRANSIT":
        s.ready = False
        return Call(TravelState(ship=s.ship, dest=s.at, dock=False, use_cargo_fuel=False), then=StandPhase.ARRIVED)
    if s.nav_status != "IN_ORBIT":
        s.ready = False
        return StandPhase.ORBIT
    if not s.ready:
        s.ready = True
        if s.supplier is not None and ctx.supervisor is not None:
            ctx.supervisor.nudge(s.supplier)
    s.awaiting_nudge = True
    return StandPhase.WAIT


async def stand_fetch_ship(s: StandByState, ctx: StepContext) -> Outcome:
    s.ready = False
    return Call(FetchShipState(ship=s.ship), then=StandPhase.SAW_SHIP)


async def stand_saw_ship(s: StandByState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    return _stand_next(s, ctx)


async def stand_arrived(s: StandByState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return StandPhase.SHIP  # where it is and what the trip left in the hold, from a fresh read


async def stand_orbit(s: StandByState, ctx: StepContext) -> Outcome:
    result = await ctx.api.fleet.orbit(s.ship)
    note_response(ctx, s.ship, result)
    s.nav_status = result.nav.status
    return _stand_next(s, ctx)


async def stand_wait(s: StandByState, ctx: StepContext) -> Outcome:
    return _stand_next(s, ctx)  # woken by the supplier: a new hold, a release, or a stop


class _StandBy:
    steps = {
        StandPhase.SHIP: stand_fetch_ship,
        StandPhase.SAW_SHIP: stand_saw_ship,
        StandPhase.ARRIVED: stand_arrived,
        StandPhase.ORBIT: stand_orbit,
        StandPhase.WAIT: stand_wait,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: StandByState, ctx: StepContext) -> None:
        """After an orbit or a wait (a transfer applied unseen?): read the ship again before anyone transfers."""
        if s.sub is None and s.phase in (StandPhase.ORBIT, StandPhase.WAIT):
            s.phase = StandPhase.SHIP
            s.ready = False

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


class Offer(_StandBy, Actor[OfferState]):
    State = OfferState


class Receive(_StandBy, Actor[ReceiveState]):
    State = ReceiveState


# --- changes the supplier sends its legs --------------------------------------------------------------------------

def _set_hold(ship: str, cargo: dict[str, int]) -> Callable[[BaseState], None]:
    """The hold of `ship` as a transfer response showed it, for its waiting stand-by node."""
    def change(node: BaseState) -> None:
        if isinstance(node, StandByState) and node.ship == ship and node.sub is None and not node.finished:
            node.cargo = dict(cargo)
            node.held = cargo.get(node.good, 0)
            wake(node)
    return apply_to_parts(StandByState, change)


def _reread(node: BaseState) -> None:
    """Read the ship again (a transfer was refused, or may have been applied unseen)."""
    if isinstance(node, StandByState) and node.sub is None and not node.finished and node.phase is StandPhase.WAIT:
        node.phase = StandPhase.SHIP
        node.ready = False
        wake(node)


def _release(node: BaseState) -> None:
    if isinstance(node, StandByState) and not node.finished and not node.released:
        node.released = True
        if node.sub is None:
            wake(node)


def _cap(units: int) -> Callable[[BaseState], None]:
    """Lower a leg's acquisition cap to `units` (running or not started yet)."""
    def change(node: BaseState) -> None:
        if isinstance(node, AcquireState) and not node.finished and units < node.units:
            node.units = units
    return change


# --- the supplier -----------------------------------------------------------------------------------------------------

def task_parts(task: BaseState | None) -> list[BaseState]:
    """A template task as a list of parts: none, the steps of a sequence, or the one actor."""
    if task is None:
        return []
    if isinstance(task, SequenceState):
        return list(task.steps)
    return [task]


def _acquisition(template: CyclicalState) -> AcquireState | None:
    return next((p for p in task_parts(template.task) if isinstance(p, AcquireState)), None)


class MultiPhase(StrEnum):
    SPAWN = "SPAWN"
    COLLECT = "COLLECT"
    TRANSFER = "TRANSFER"


class MultiStepSupplierState(SupplierState):
    kind: Literal["multi_step_supply"] = "multi_step_supply"
    phase: MultiPhase = MultiPhase.SPAWN

    steps: list[list[CyclicalState]]
    meet: list[str] = []  # where step i hands over to step i + 1

    # The batch: leg actor ids per step (restarts included), the first step's caps, finished legs' final states.
    legs: list[list[str]] = []
    leg_ships: dict[str, str] = {}  # leg actor id -> ship
    ship_legs: dict[str, str] = {}  # ship -> its latest leg's actor id
    caps: dict[str, int] = {}
    done_legs: dict[str, CyclicalState] = {}
    released: list[str] = []  # "receivers:<step>" / "offers:<step>": releases already sent
    cut_pending: bool = False
    transfer: dict[str, Any] | None = None  # the transfer chosen: giver, receiver, units, their leg ids
    problems: list[str] = []

    @model_validator(mode="after")
    def _check(self) -> "MultiStepSupplierState":
        if not self.steps or any(not step for step in self.steps):
            raise ValueError("a multi-step supplier needs at least one step, each with at least one leg")
        if any(_acquisition(leg) is None for leg in self.steps[0]):
            raise ValueError("every first-step leg's task needs an acquisition (an AcquireState)")
        if any(_acquisition(leg) is not None for step in self.steps[1:] for leg in step):
            raise ValueError("only first-step legs acquire")
        ships = self.ships()
        if len(set(ships)) != len(ships):
            raise ValueError(f"a ship is in two legs: {ships}")
        for i in range(len(self.meet), len(self.steps) - 1):
            if i > 0:
                raise ValueError(f"no meeting point between steps {i} and {i + 1}")
            self.meet.append(_acquisition(self.steps[0][0]).at)
        return self

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.ships()}  # lent to the legs; the supplier transfers between them

    def ships(self) -> list[str]:
        return [leg.ship for step in self.steps for leg in step]

    def capacity(self, holds: dict[str, int]) -> int:
        return min(sum(holds.get(leg.ship, 0) for leg in step) for step in self.steps)

    def cut(self, units: int) -> None:
        self.units = units
        self.cut_pending = True
        if not self._step_done(0):
            self.pipeline = min(self.pipeline, max(0, units - self.dropped))
        if self.phase is not MultiPhase.SPAWN:
            self.busy_until = WAKE  # forward it to the legs now

    def _step_done(self, i: int) -> bool:
        return bool(self.legs) and all(leg in self.done_legs for leg in self.legs[i])


def _shares(units: int, holds: list[int]) -> list[int]:
    """`units` split over legs in proportion to their holds (as even as possible without holds)."""
    weights = holds if sum(holds) > 0 else [1] * len(holds)
    total = sum(weights)
    shares = [units * w // total for w in weights]
    for i in sorted(range(len(shares)), key=lambda i: -weights[i])[:units - sum(shares)]:
        shares[i] += 1
    return shares


def _build(s: MultiStepSupplierState, i: int, template: CyclicalState, prepare: Prepare,
           share: int = 0) -> CyclicalState:
    """A leg of step i from its template: the start condition and the task's end filled in."""
    last = len(s.steps) - 1
    parts = [p.model_copy(deep=True) for p in task_parts(template.task)]
    if i == 0:
        acquire = next(p for p in parts if isinstance(p, AcquireState))
        acquire.good, acquire.units = s.good, share
    if i == last:
        parts.append(s.dropoff.model_copy(deep=True, update={"good": s.good}))
    else:
        parts.append(OfferState(ship=template.ship, good=s.good, at=s.meet[i], supplier=s.actor_id))
    start = template.start
    if i > 0:
        start = ReceiveState(ship=template.ship, good=s.good, at=s.meet[i - 1], supplier=s.actor_id)
    return template.model_copy(deep=True, update={
        "actor_id": uuid4().hex,
        "prepare": prepare,
        "start": start,
        "task": SequenceState(ship=template.ship, steps=parts),
    })


def _aboard(leg: BaseState, good: str) -> int:
    """Units of the good aboard the leg's ship when it ended, from the last part that saw its hold."""
    for node in reversed(history(leg)):
        if isinstance(node, (StandByState, AcquireState)):
            return node.held
        if isinstance(node, DropOffState):
            return node.cargo.get(good, 0)
    return 0


def _report(s: MultiStepSupplierState) -> None:
    done = list(s.done_legs.values())
    s.dropped = sum(n.dropped for leg in done for n in history(leg) if isinstance(n, DropOffState))
    first = [s.done_legs[leg] for leg in s.legs[0] if leg in s.done_legs]
    s.acquired = sum(n.gained for leg in first for n in history(leg) if isinstance(n, AcquireState))
    s.left = sum(_aboard(s.done_legs[leg], s.good) for leg in s.ship_legs.values() if leg in s.done_legs)
    if s._step_done(0):
        carried = sum(n.held for leg in first for n in history(leg) if isinstance(n, AcquireState))
        s.pipeline = max(0, carried - s.dropped - s.left)
    else:
        s.pipeline = max(0, s.units - s.dropped - s.left)


def _add(s: MultiStepSupplierState, i: int, leg: CyclicalState) -> None:
    s.legs[i].append(leg.actor_id)
    s.leg_ships[leg.actor_id] = leg.ship
    s.ship_legs[leg.ship] = leg.actor_id


async def multi_spawn(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
    s.legs = [[] for _ in s.steps]
    if s.prepare is Prepare.TERMINATE:  # no more work: each ship runs only its terminate part
        s.pipeline = 0
        built = []
        for i, step in enumerate(s.steps):
            for template in step:
                leg = template.model_copy(deep=True, update={"actor_id": uuid4().hex, "prepare": Prepare.TERMINATE})
                _add(s, i, leg)
                built.append(leg)
        return Spawn(built, then=MultiPhase.COLLECT, wait="any")
    if s.dropoff is None:
        raise SupplyError("no drop-off: the consumer sets one on every batch")
    s.pipeline = s.units
    shares = _shares(s.units, [s.holds.get(leg.ship, 0) for leg in s.steps[0]])
    built = []
    for i, step in enumerate(s.steps):
        for j, template in enumerate(step):
            leg = _build(s, i, template, s.prepare, shares[j] if i == 0 else 0)
            _add(s, i, leg)
            built.append(leg)
    s.caps = {leg: share for leg, share in zip(s.legs[0], shares)}
    s.awaiting_nudge = True  # a leg ready at a meeting point nudges
    return Spawn(built, then=MultiPhase.COLLECT, wait="any")


def _restarts(s: MultiStepSupplierState) -> list[CyclicalState]:
    """Later-step legs that finished their task while the step before still runs: start them again (RESET)."""
    out = []
    for i in range(1, len(s.steps)):
        if s._step_done(i - 1):
            continue
        for template in s.steps[i]:
            leg = s.done_legs.get(s.ship_legs[template.ship])
            if leg is not None and leg.status is Status.DONE and leg.ran_task:
                new = _build(s, i, template, Prepare.RESET)
                _add(s, i, new)
                out.append(new)
    return out


def _releases(s: MultiStepSupplierState) -> list[tuple[str, Callable[[BaseState], None]]]:
    out = []
    for i in range(len(s.steps) - 1):
        if s._step_done(i) and f"receivers:{i + 1}" not in s.released:  # no giver left: go with what is aboard
            s.released.append(f"receivers:{i + 1}")
            out += [(leg, apply_to_parts(ReceiveState, _release)) for leg in s.legs[i + 1] if leg not in s.done_legs]
        if s._step_done(i + 1) and f"offers:{i}" not in s.released:  # no receiver left: keep what is aboard
            s.released.append(f"offers:{i}")
            out += [(leg, apply_to_parts(OfferState, _release)) for leg in s.legs[i] if leg not in s.done_legs]
    return out


def _cuts(s: MultiStepSupplierState, ctx: StepContext) -> list[tuple[str, Callable[[BaseState], None]]]:
    """Lower the first step's acquisition caps so that the step acquires at most `units` in all."""
    gained = {}
    for leg in s.legs[0]:
        state = s.done_legs.get(leg) or ctx.supervisor.get(leg)
        nodes = [*history(state), *for_each_part(state)]
        gained[leg] = sum({id(n): n.gained for n in nodes if isinstance(n, AcquireState)}.values())
    budget = s.units - sum(gained.values())
    out = []
    for leg in s.legs[0]:
        if leg in s.done_legs:
            continue
        extra = max(0, min(s.caps[leg] - gained[leg], budget))
        budget -= extra
        cap = gained[leg] + extra
        if cap < s.caps[leg]:
            s.caps[leg] = cap
            out.append((leg, apply_to_parts(AcquireState, _cap(cap))))
    return out


def _standing(ctx: StepContext, leg: str, kind: type[StandByState]) -> StandByState | None:
    """The leg's stand-by node of `kind`, if it is running, ready and waiting."""
    state = ctx.supervisor.get(leg)
    if state is None or state.finished:
        return None
    node = state.active_path()[-1]
    if isinstance(node, kind) and node.ready and node.phase is StandPhase.WAIT and not node.over():
        return node
    return None


def _pick_transfer(s: MultiStepSupplierState, ctx: StepContext) -> dict[str, Any] | None:
    for i in range(len(s.steps) - 1):
        givers = [(leg, n) for leg in s.legs[i] if leg not in s.done_legs
                  and (n := _standing(ctx, leg, OfferState)) is not None]
        receivers = [(leg, n) for leg in s.legs[i + 1] if leg not in s.done_legs
                     and (n := _standing(ctx, leg, ReceiveState)) is not None and free_room(n) > 0]
        if givers and receivers:
            give_leg, giver = givers[0]
            take_leg, receiver = max(receivers, key=lambda r: free_room(r[1]))
            return {"giver": giver.ship, "receiver": receiver.ship, "units": min(giver.held, free_room(receiver)),
                    "giver_leg": give_leg, "receiver_leg": take_leg}
    return None


def _absorb(s: MultiStepSupplierState) -> None:
    for leg in newly_finished_children(s, CyclicalState, allow_failed=True):
        s.done_legs[leg.actor_id] = leg
        if leg.status is not Status.DONE:
            s.problems.append(f"{leg.ship}: {leg.last_error or leg.status.value}")


async def multi_collect(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
    _absorb(s)
    restarts = _restarts(s)
    _report(s)
    changes = _releases(s)
    if s.cut_pending:
        s.cut_pending = False
        changes += _cuts(s, ctx)
    if changes:
        await asyncio.gather(*(ctx.supervisor.update(leg, change) for leg, change in changes))
    if restarts:
        s.busy_until = WAKE  # then look for a transfer
        s.awaiting_nudge = True
        return Spawn(restarts, then=MultiPhase.COLLECT, wait="any")
    s.transfer = _pick_transfer(s, ctx)
    if s.transfer is not None:
        s.busy_until = WAKE
        return MultiPhase.TRANSFER
    if running_children(s):
        s.awaiting_nudge = True
        return MultiPhase.COLLECT
    if s.problems and s.dropped == 0 and s.prepare is not Prepare.TERMINATE:
        raise SupplyError("; ".join(s.problems))
    s.pipeline = 0
    return None


async def multi_transfer(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
    _absorb(s)  # legs that finished since the last step (dealt with in COLLECT, next)
    t, s.transfer = s.transfer, None
    s.busy_until = WAKE  # then look for the next transfer
    try:
        result = await ctx.api.fleet.transfer(t["giver"], s.good, t["units"], t["receiver"])
    except Exception as error:
        if error_code(error) not in TRANSFER_TARGET_CODES:
            raise
        await _reread_both(ctx, t)  # a ship left, or has less room than it showed
        return MultiPhase.COLLECT
    note_response(ctx, t["giver"], result)
    note_cargo(ctx, t["receiver"], result.targetCargo)
    giver_hold = {item.symbol: item.units for item in result.cargo.inventory}
    receiver_hold = {item.symbol: item.units for item in result.targetCargo.inventory}
    await asyncio.gather(ctx.supervisor.update(t["giver_leg"], _set_hold(t["giver"], giver_hold)),
                         ctx.supervisor.update(t["receiver_leg"], _set_hold(t["receiver"], receiver_hold)))
    return MultiPhase.COLLECT


async def _reread_both(ctx: StepContext, t: dict[str, Any]) -> None:
    await asyncio.gather(*(ctx.supervisor.update(t[leg], apply_to_parts(StandByState, _reread))
                           for leg in ("giver_leg", "receiver_leg")))


class MultiStepSupplier(Actor[MultiStepSupplierState]):
    State = MultiStepSupplierState
    steps = {
        MultiPhase.SPAWN: multi_spawn,
        MultiPhase.COLLECT: multi_collect,
        MultiPhase.TRANSFER: multi_transfer,
    }
    priority = Priority.INCOME

    @staticmethod
    async def reconcile(s: MultiStepSupplierState, ctx: StepContext) -> None:
        """After a failed or lost transfer, both legs read their ships again. In any case look at once: nudges from
        legs that got ready are not kept across a restart."""
        if s.phase is MultiPhase.TRANSFER and s.transfer is not None:
            await _reread_both(ctx, s.transfer)
            s.transfer = None
            s.phase = MultiPhase.COLLECT
        if s.phase is not MultiPhase.SPAWN:
            s.busy_until = WAKE

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)
