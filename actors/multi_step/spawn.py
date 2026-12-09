"""Spawning the legs: one cyclical actor per ship, sized to what is still needed."""
from typing import Callable
from uuid import uuid4

from actors.cyclical import CyclicalState, Prepare
from actors.multi_step.stand_state import OfferState, ReceiveState, StandByState
from actors.multi_step.state import MultiPhase, MultiStepSupplierState
from actors.multi_step.templates import task_parts
from actors.sequence import SequenceState
from actors.supply import AcquireState, DropOffState, SupplyError
from runtime.actor import Outcome, Spawn, StepContext
from runtime.parts import history
from runtime.state import BaseState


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
    start = template.start
    if i > 0:
        start = ReceiveState(ship=template.ship, good=s.good, at=s.meet[i - 1], supplier=s.actor_id, burn=s.burn,
                             time_value=s.time_value)
    task = SequenceState(ship=template.ship, steps=_leg_parts(s, i, template, share))
    return template.model_copy(deep=True, update={"actor_id": uuid4().hex, "prepare": prepare, "start": start,
                                                  "task": task})


def _leg_parts(s: MultiStepSupplierState, i: int, template: CyclicalState, share: int) -> list[BaseState]:
    """The template's task parts; step 0 acquires `share`; the last step drops off, the others offer the good."""
    parts = [p.model_copy(deep=True) for p in task_parts(template.task)]
    if i == 0:
        acquire = next(p for p in parts if isinstance(p, AcquireState))
        acquire.good, acquire.units = s.good, share
    if i == len(s.steps) - 1:
        return parts + [s.dropoff.model_copy(deep=True, update={"good": s.good})]
    return parts + [OfferState(ship=template.ship, good=s.good, at=s.meet[i], supplier=s.actor_id, burn=s.burn,
                               time_value=s.time_value)]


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
    built = _terminate_legs(s) if s.prepare is Prepare.TERMINATE else _work_legs(s)
    return Spawn(built, then=MultiPhase.COLLECT, wait="any")


def _terminate_legs(s: MultiStepSupplierState) -> list[CyclicalState]:
    """No more work: each ship runs only its terminate part."""
    s.pipeline = 0
    update = {"prepare": Prepare.TERMINATE}
    return _added(s, lambda i, j, template: template.model_copy(deep=True, update={**update, "actor_id": uuid4().hex}))


def _work_legs(s: MultiStepSupplierState) -> list[CyclicalState]:
    if s.dropoff is None:
        raise SupplyError("no drop-off: the consumer sets one on every batch")
    s.pipeline = s.units
    shares = _shares(s.units, [s.holds.get(leg.ship, 0) for leg in s.steps[0]])
    built = _added(s, lambda i, j, template: _build(s, i, template, s.prepare, shares[j] if i == 0 else 0))
    s.caps = {leg: share for leg, share in zip(s.legs[0], shares)}
    s.awaiting_nudge = True  # a leg ready at a meeting point nudges
    return built


def _added(s: MultiStepSupplierState, make: Callable[[int, int, CyclicalState], CyclicalState]) -> list[CyclicalState]:
    """`make(step, index, template)` for every template, each added to the legs."""
    built = [(i, make(i, j, template)) for i, step in enumerate(s.steps) for j, template in enumerate(step)]
    for i, leg in built:
        _add(s, i, leg)
    return [leg for _, leg in built]
