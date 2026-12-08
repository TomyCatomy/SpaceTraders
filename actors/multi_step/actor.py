"""The MultiStepSupplier actor: collect finished legs, transfer between ready ones."""
import asyncio
from typing import Any, Callable

from actors.cyclical import Prepare
from actors.multi_step.adjust import _absorb, _changes, _pick_transfer, _restarts
from actors.multi_step.spawn import _report, multi_spawn
from actors.multi_step.stand_state import StandByState
from actors.multi_step.state import MultiPhase, MultiStepSupplierState
from actors.multi_step.templates import _reread, _set_hold
from actors.supply import WAKE, SupplyError
from client.errors import TRANSFER_TARGET_CODES, error_code, is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Outcome, Spawn, StepContext
from runtime.parts import apply_to_parts
from runtime.state import BaseState, running_children
from runtime.writeback import note_cargo, note_response


async def multi_collect(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
    _absorb(s)
    restarts = _restarts(s)
    _report(s)
    changes = _changes(s, ctx)
    if changes:
        await asyncio.gather(*(ctx.supervisor.update(leg, change) for leg, change in changes))
    if restarts:
        s.busy_until = WAKE  # then look for a transfer
        s.awaiting_nudge = True
        return Spawn(restarts, then=MultiPhase.COLLECT, wait="any")
    return _transfer_or_wait(s, ctx)


def _transfer_or_wait(s: MultiStepSupplierState, ctx: StepContext) -> Outcome:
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
    await asyncio.gather(*(ctx.supervisor.update(leg, change) for leg, change in _transferred(ctx, t, result)))
    return MultiPhase.COLLECT


def _transferred(ctx: StepContext, t: dict[str, Any], result) -> list[tuple[str, Callable[[BaseState], None]]]:
    """Write both holds back to the cache; the changes that tell both legs their new holds."""
    note_response(ctx, t["giver"], result)
    note_cargo(ctx, t["receiver"], result.targetCargo)
    giver_hold = {item.symbol: item.units for item in result.cargo.inventory}
    receiver_hold = {item.symbol: item.units for item in result.targetCargo.inventory}
    return [(t["giver_leg"], _set_hold(t["giver"], giver_hold)),
            (t["receiver_leg"], _set_hold(t["receiver"], receiver_hold))]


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
