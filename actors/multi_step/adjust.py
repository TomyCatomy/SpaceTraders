"""Between batches: restarts, releases, cuts, and the transfer to make next."""
from typing import Any, Callable

from actors.cyclical import CyclicalState, Prepare
from actors.multi_step.spawn import _add, _build
from actors.multi_step.stand_state import OfferState, ReceiveState, StandByState, StandPhase
from actors.multi_step.state import MultiStepSupplierState
from actors.multi_step.templates import _cap, _release
from actors.supply import AcquireState, free_room
from runtime.actor import StepContext
from runtime.parts import apply_to_parts, for_each_part, history
from runtime.state import BaseState, Status, newly_finished_children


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
