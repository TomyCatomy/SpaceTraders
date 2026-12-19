"""What a round learns from lent ships and finished batches, and how it ends: spawn, cut, wait or wind down."""
import math

from actors.build_gate.live import progress_of
from actors.build_gate.plan import wind_down
from actors.build_gate.state import BuildGateError, BuildGateState, GateBatch, GatePhase
from actors.supply import DirectTradeSupplierState, SupplierState, cut_supply
from models.systems.jump_gate import Construction
from runtime.actor import Outcome, Spawn, StepContext
from runtime.leases import ship_lease
from runtime.state import Status, newly_finished_children, running_children


def take_offered(s: BuildGateState, ctx: StepContext) -> None:
    """Lent ships that are free now join `borrowed` (leased with this step's commit); the others wait in `offered`
    (their lender's copy is still ending)."""
    leases = getattr(ctx.supervisor, "leases", None)
    free = [ship for ship in s.offered
            if leases is None or not leases.conflicts(s.actor_id, s.parent_id, {ship_lease(ship)})]
    s.borrowed = [*s.borrowed, *free]
    s.offered = [ship for ship in s.offered if ship not in free]


def absorb(s: BuildGateState) -> int:
    """Take over the batches that finished since the last step; how many."""
    if not s.spawned:
        return 0
    finished = newly_finished_children(s, SupplierState, allow_failed=True)
    for batch in finished:
        info = s.batches.pop(batch.actor_id, None)
        if info is not None:
            _absorb_batch(s, batch, info)
    _release_leaving(s)
    return len(finished)


def _release_leaving(s: BuildGateState) -> None:
    """Ships taken out while buying leave once their batch has been taken over."""
    busy = {batch.ship for batch in s.batches.values()}
    for ship in [ship for ship in s.leaving if ship not in busy]:
        s.forget_ship(ship)


def _absorb_batch(s: BuildGateState, batch: SupplierState, info: GateBatch) -> None:
    s.acquired, s.supplied, s.left = s.acquired + batch.acquired, s.supplied + batch.dropped, s.left + batch.left
    s.spent += getattr(batch, "spent", 0)
    if batch.dropped > 0:
        s.ship_failures[info.ship] = 0
    if batch.status is Status.DONE:
        return
    s.ship_failures[info.ship] = s.ship_failures.get(info.ship, 0) + 1
    s.problems = [*s.problems[-19:], f"{info.ship} buying {info.good}: {batch.last_error or batch.status.value}"]
    if s.ship_failures[info.ship] >= s.max_failures and info.ship not in s.given_up:
        s.given_up.append(info.ship)


def sample(s: BuildGateState, ctx: StepContext) -> None:
    """The running batches' pipelines per good, and what they may still spend."""
    s.sampled, s.committed, s.inflight = {}, 0, {}
    for batch_id, info in s.batches.items():
        live = ctx.supervisor.get(batch_id)
        if isinstance(live, SupplierState) and not live.finished:
            for name, value in progress_of(live).items():
                s.inflight[name] = s.inflight.get(name, 0) + value
        pipeline = live.pipeline if isinstance(live, SupplierState) and not live.finished else 0
        s.sampled[info.good] = s.sampled.get(info.good, 0) + pipeline
        s.committed += pipeline * info.unit_price


def see_site(s: BuildGateState, construction: Construction) -> None:
    s.complete = construction.isComplete
    s.remaining = {m.tradeSymbol: max(0, m.required - m.fulfilled) for m in construction.materials}


def cuts(s: BuildGateState, ctx: StepContext) -> list:
    """`cut_supply` changes taking the excess (pipelines above what is still required) off the running batches,
    latest first; everything once the site is complete."""
    excess = {good: math.inf if s.complete else sampled - s.remaining.get(good, 0)
              for good, sampled in s.sampled.items()}
    changes = []
    for batch_id in reversed(list(s.batches)):
        good, live = s.batches[batch_id].good, ctx.supervisor.get(batch_id)
        if excess.get(good, 0) <= 0 or not isinstance(live, SupplierState) or live.finished or live.units <= 0:
            continue
        cut = min(excess[good], live.units)
        excess[good] -= cut
        changes.append(ctx.supervisor.update(batch_id, cut_supply(live.units - cut)))
    return changes


def spawn(s: BuildGateState, ctx: StepContext, new: list[DirectTradeSupplierState]) -> Outcome:
    for batch in new:
        info = GateBatch(ship=batch.ship, good=batch.good, market=batch.market, unit_price=batch.stop_above)
        s.batches[batch.actor_id] = s.last_batch[batch.ship] = info
    s.spawned_batches += len(new)
    s.busy_until, s.awaiting_nudge = ctx.clock.now() + s.poll, s.borrow_wanted > 0
    return Spawn(new, then=GatePhase.PLAN, wait="any")


def wait(s: BuildGateState, ctx: StepContext) -> Outcome:
    """Plan again when a batch finishes, a lent ship arrives (nudge) or after `poll`."""
    if not running_children(s) and len(s.borrowed) >= s.borrow and _no_ship_left(s):
        raise BuildGateError(f"no ship left to supply {s.remaining}: {'; '.join(s.problems[-3:]) or 'none given'}")
    s.busy_until, s.awaiting_nudge = ctx.clock.now() + s.poll, s.borrow_wanted > 0
    return GatePhase.PLAN


def _no_ship_left(s: BuildGateState) -> bool:
    return all(ship in s.given_up or not s.holds.get(ship) for ship in s.all_ships()) and not s.offered


def finish(s: BuildGateState) -> Outcome:
    """The site is complete and no batch runs: every ship that ran a batch winds down (sells what is left)."""
    s.borrow_wanted = 0
    batches = wind_down(s)
    if not batches:
        return None
    s.terminated = [batch.actor_id for batch in batches]
    return Spawn(batches, then=GatePhase.TERMINATED)
