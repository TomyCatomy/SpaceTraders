"""The FulfillContract actor and its steps."""
import asyncio
import math

from actors.contract.batches import _absorb, _cuts, _plan, _see_contract, _terminate
from actors.contract.state import Batch, ContractError, ContractPhase, ContractState, _remembers_infeasible
from actors.fetch import FetchContractState, FetchShipsState
from actors.supply import SupplierState
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.state import Status, finished_children, finished_sub, running_children
from runtime.writeback import note_response


async def fetch_ships(s: ContractState, ctx: StepContext) -> Outcome:
    return Call(FetchShipsState(), then=ContractPhase.SAW_SHIPS)


@_remembers_infeasible
async def saw_ships(s: ContractState, ctx: StepContext) -> Outcome:
    ships = {ship.symbol: ship for ship in finished_sub(s, FetchShipsState).result}
    for supplier in s.suppliers:
        for symbol in supplier.ships():
            if symbol not in ships:
                raise ContractError(f"no ship {symbol}")
            s.holds[symbol] = ships[symbol].cargo.capacity
    return ContractPhase.PLAN


async def plan(s: ContractState, ctx: StepContext) -> Outcome:
    _absorb(s)
    s.sampled = {}
    for batch_id, info in s.batches.items():
        live = ctx.supervisor.get(batch_id)
        pipeline = live.pipeline if isinstance(live, SupplierState) and not live.finished else 0
        s.sampled[info.good] = s.sampled.get(info.good, 0) + pipeline
    return Call(FetchContractState(contract_id=s.contract_id), then=ContractPhase.SAW_CONTRACT)


@_remembers_infeasible
async def saw_contract(s: ContractState, ctx: StepContext) -> Outcome:
    absorbed = _absorb(s)
    _see_contract(s, finished_sub(s, FetchContractState).result)
    running = running_children(s)
    if absorbed and not s.fulfilled:
        # A batch finished between taking the pipelines and the read: whether its deliveries are in the read is
        # unknown, so its sample cannot be trusted. Take them again and read again.
        s.busy_until = ctx.clock.now()
        return ContractPhase.PLAN
    if s.fulfilled and not running:
        return _terminate(s)
    if not any(s.remaining.values()) and not running:
        return ContractPhase.FULFILL  # all delivered: fulfilled even when asked to stop
    if s.stop_requested:
        if running:
            await asyncio.gather(*_cuts(s, ctx, {info.good: math.inf for info in s.batches.values()}))
            s.busy_until = ctx.clock.now() + s.poll
            return ContractPhase.PLAN  # waits for the batches to finish
        return _terminate(s)
    new, excess = _plan(s)
    if excess:
        await asyncio.gather(*_cuts(s, ctx, excess))
    if new:
        for index, batch in new:
            s.batches[batch.actor_id] = Batch(supplier=index, good=batch.good)
        s.spawned_batches += len(new)
        s.busy_until = ctx.clock.now() + s.poll  # plan again after `poll` even if no batch finishes
        return Spawn([batch for _, batch in new], then=ContractPhase.PLAN, wait="any")
    if not running:
        raise ContractError(f"cannot supply {s.remaining}: {'; '.join(s.problems[-3:]) or 'no idle supplier'}")
    s.busy_until = ctx.clock.now() + s.poll
    return ContractPhase.PLAN  # waits for a batch to finish, or `poll`


async def fulfill(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.fulfill(s.contract_id)
    note_response(ctx, None, result)
    s.fulfilled = result.contract.fulfilled
    s.earned += s.on_fulfilled
    return _terminate(s)


async def terminated(s: ContractState, ctx: StepContext) -> Outcome:
    for batch in finished_children(s, SupplierState, allow_failed=True):
        if batch.status is not Status.DONE:
            s.problems.append(f"terminating supplier {batch.good}: {batch.last_error or batch.status.value}")
    return None


class FulfillContract(Actor[ContractState]):
    State = ContractState
    steps = {
        ContractPhase.SHIPS: fetch_ships,
        ContractPhase.SAW_SHIPS: saw_ships,
        ContractPhase.PLAN: plan,
        ContractPhase.SAW_CONTRACT: saw_contract,
        ContractPhase.FULFILL: fulfill,
        ContractPhase.TERMINATED: terminated,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ContractError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: ContractState, ctx: StepContext) -> None:
        """A fulfill may have been applied unseen: plan again, which reads the contract (`fulfilled`)."""
        if s.sub is None and s.phase is ContractPhase.FULFILL:
            s.phase = ContractPhase.PLAN
