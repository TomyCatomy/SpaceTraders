"""PlanContract's sourcing decision, and the DIVERT and release steps (the rule is sourcing.py)."""
import asyncio
from datetime import timedelta

from actors.contract_plan.candidates import buy_option, extraction_options
from actors.contract_plan.divert_state import DIVERT_WAIT
from actors.contract_plan.sourcing import MIN_WINDOW, decide
from actors.contract_plan.sourcing_models import Sourcing
from actors.contract_plan.state import ContractPlanState
from models.contracts.contract import ContractOrder
from runtime.actor import StepContext

ONLY_WINDOW = 3600  # mode `only` (nothing is bought): the claim lasts at least this many seconds ...
ONLY_FACTOR = 10  # ... and this many times the operations' estimated time


def _open_units(s: ContractPlanState) -> dict[str, tuple[int, str]]:
    """good -> (units still to deliver, where)."""
    out: dict[str, tuple[int, str]] = {}
    for t in s.deliveries:
        left = t.unitsRequired - t.unitsFulfilled
        if left > 0:
            out[t.tradeSymbol] = (out.get(t.tradeSymbol, (0, ""))[0] + left, t.destinationSymbol)
    return out


def has_extraction(s: ContractPlanState, ctx: StepContext, term: ContractOrder) -> bool:
    """Whether a running extraction operation yields the term's good (a good no market sells may come from one)."""
    return bool(extraction_options(s, ctx, term.tradeSymbol, term.destinationSymbol))


def decide_sourcing(s: ContractPlanState, ctx: StepContext) -> None:
    """Decide once, before borrowing and accepting, where each good comes from (sourcing.py) and keep it on the plan."""
    if s.sourcing is not None:
        return
    only = s.extraction == "only"  # extraction supplies all of it: no buy option, so no window to compare with
    goods = [decide(good, units, None if only else buy_option(s, good, dest), extraction_options(s, ctx, good, dest),
                    s.extraction) for good, (units, dest) in _open_units(s).items()]
    for good in goods if only else []:  # nothing else can supply it: the claim waits for the operations, generously
        good.window_seconds = max(ONLY_WINDOW, ONLY_FACTOR * max([c.seconds for c in good.choices], default=0))
    s.sourcing = Sourcing(mode=s.extraction, goods=goods)


def units_to_buy(s: ContractPlanState) -> int:
    """Units the plan buys (all of them without a sourcing decision), for the borrowing."""
    if s.sourcing is None:
        return sum(t.unitsRequired - t.unitsFulfilled for t in s.deliveries)
    return sum(g.buy_units for g in s.sourcing.goods)


def needs_diversion(s: ContractPlanState) -> bool:
    return s.sourcing is not None and bool(s.sourcing.choices()) and not s.diversion.done


async def divert_wait(s: ContractPlanState, ctx: StepContext) -> bool:
    """One DIVERT step. The first asks (the dispatcher serves `diversion_request`); then it waits, woken by the
    dispatcher's answer or at DIVERT_WAIT, and ends by telling the operations that did not answer to forget the
    claim. True while still waiting."""
    d, now = s.diversion, ctx.clock.now()
    if d.asked_until is None:
        window = max((g.window_seconds for g in s.sourcing.goods if g.choices), default=MIN_WINDOW.total_seconds())
        d.asked_until, d.claim_until = now + DIVERT_WAIT, now + timedelta(seconds=window)
    elif d.answered or now >= d.asked_until:
        wanted = {c.op_id for _, c in s.sourcing.choices()}
        await release(ctx, s, sorted(wanted - set(d.granted)))
        d.done, s.busy_until = True, None
        return False
    s.busy_until, s.awaiting_nudge = d.asked_until, True
    return True


async def release(ctx: StepContext, s: ContractPlanState, op_ids: list[str]) -> None:
    """Tell operations to forget this plan's claims (idempotent; an operation that is gone is skipped)."""
    holder = s.actor_id

    async def one(op_id: str) -> None:
        try:
            await ctx.supervisor.update(op_id, lambda state: state.release_diversion(holder))
        except KeyError:
            pass
    await asyncio.gather(*(one(op_id) for op_id in op_ids))
