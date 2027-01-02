"""The BuildGate actor and its round steps."""
import asyncio

from actors.build_gate.plan import plan_batches
from actors.build_gate.reads import fetch_hold, fetch_market, fetch_waypoints, saw_hold, saw_market, saw_waypoints
from actors.build_gate.returns import return_idle_loans
from actors.build_gate.rounds import absorb, cuts, finish, sample, see_site, spawn, take_offered, wait
from actors.build_gate.state import BuildGateError, BuildGateState, GatePhase
from actors.fetch import FetchAgentState, FetchConstructionState
from actors.supply import SupplierState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.state import Status, finished_children, finished_sub, running_children


async def plan(s: BuildGateState, ctx: StepContext) -> Outcome:
    take_offered(s, ctx)
    absorb(s)
    if any(ship not in s.holds for ship in s.all_ships()):
        s.busy_until = ctx.clock.now()  # read a joined ship's hold now, not when a running batch finishes
        return GatePhase.HOLD
    sample(s, ctx)
    return Call(FetchConstructionState(system=s.system, waypoint=s.gate), then=GatePhase.SAW_SITE)


async def saw_site(s: BuildGateState, ctx: StepContext) -> Outcome:
    absorbed = absorb(s)
    see_site(s, finished_sub(s, FetchConstructionState).result)
    if absorbed and not s.complete:
        # A batch finished between taking the pipelines and the read: whether its supply is in the read is unknown.
        s.busy_until = ctx.clock.now()
        return GatePhase.PLAN
    await asyncio.gather(*cuts(s, ctx))
    if s.complete:
        return wait(s, ctx) if running_children(s) else finish(s)
    if all(units <= s.sampled.get(good, 0) for good, units in s.remaining.items()):
        s.waiting, s.borrow_wanted = {}, 0
        return wait(s, ctx)  # the running batches cover the rest
    return Call(FetchAgentState(), then=GatePhase.SAW_CREDITS)


async def saw_credits(s: BuildGateState, ctx: StepContext) -> Outcome:
    s.credits = finished_sub(s, FetchAgentState).result.credits
    if absorb(s):  # a batch finished since the pipelines were taken: take them and read the site again
        s.busy_until = ctx.clock.now()
        return GatePhase.PLAN
    new = plan_batches(s, ctx)
    return_idle_loans(s, ctx, new)
    return spawn(s, ctx, new) if new else wait(s, ctx)


async def terminated(s: BuildGateState, ctx: StepContext) -> Outcome:
    for batch in finished_children(s, SupplierState, allow_failed=True):
        if batch.status is not Status.DONE:
            s.problems = [*s.problems[-19:], f"winding down {batch.good}: {batch.last_error or batch.status.value}"]
    return None


class BuildGate(Actor[BuildGateState]):
    State = BuildGateState
    steps = {
        GatePhase.WAYPOINTS: fetch_waypoints,
        GatePhase.SAW_WAYPOINTS: saw_waypoints,
        GatePhase.MARKET: fetch_market,
        GatePhase.SAW_MARKET: saw_market,
        GatePhase.HOLD: fetch_hold,
        GatePhase.SAW_HOLD: saw_hold,
        GatePhase.PLAN: plan,
        GatePhase.SAW_SITE: saw_site,
        GatePhase.SAW_CREDITS: saw_credits,
        GatePhase.TERMINATED: terminated,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, BuildGateError) or is_permanent_error(error)
