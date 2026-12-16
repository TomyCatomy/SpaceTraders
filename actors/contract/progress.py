"""What FulfillContract learns from a contract read and from finished batches, and how a planning round ends."""
from actors.contract.state import Batch, ContractError, ContractPhase, ContractState
from actors.supply import SupplierState
from models.contracts.contract import Contract
from runtime.actor import Outcome, Spawn, StepContext
from runtime.state import Status, newly_finished_children, running_children

CONTINUE = object()  # `_ending`: no end yet, plan batches


def _see_contract(s: ContractState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise ContractError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT is supported")
    if not contract.accepted:
        raise ContractError(f"contract {contract.id} is not accepted")
    s.fulfilled = contract.fulfilled
    s.on_fulfilled = contract.terms.payment.onFulfilled
    s.remaining = {}
    for term in contract.terms.deliver or []:
        s.remaining[term.tradeSymbol] = s.remaining.get(term.tradeSymbol, 0) + term.unitsRequired - term.unitsFulfilled


def _absorb(s: ContractState) -> int:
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


def _release_leaving(s: ContractState) -> None:
    """Buyers taken out while buying leave once their batch has been taken over (their lease goes with `gone`)."""
    busy = {ship for info in s.batches.values() for ship in s.suppliers[info.supplier].ships()}
    done = [ship for ship in s.leaving if ship not in busy]
    s.leaving = [ship for ship in s.leaving if ship in busy]
    s.gone = [*s.gone, *done]


def sample_diverted(s: ContractState, ctx: StepContext) -> None:
    """What the operations carrying units for the contract still owe, per good, counts as pipeline (as a batch's
    does: taken before the contract is read, so a delivery in between counts twice and the plan errs on too little)."""
    s.diverted_units, now = 0, ctx.clock.now()
    for op_id in s.diverted:
        live = ctx.supervisor.get(op_id)
        owed = {} if live is None or live.finished else live.diverted_outstanding(s.contract_id, now)
        for good, units in owed.items():
            s.sampled[good] = s.sampled.get(good, 0) + units
            s.diverted_units += units
        if live is not None:
            s.note_diverted(op_id, live)


def _absorb_batch(s: ContractState, batch: SupplierState, info: Batch) -> None:
    s.acquired += batch.acquired
    s.delivered += batch.dropped
    s.left += batch.left
    if batch.dropped > 0:
        s.batch_failures[info.supplier] = 0
    if batch.status is not Status.DONE:
        _count_failure(s, batch, info)
    s.batch_done(batch, info)


def _count_failure(s: ContractState, batch: SupplierState, info: Batch) -> None:
    s.batch_failures[info.supplier] = s.batch_failures.get(info.supplier, 0) + 1
    s.problems.append(f"{batch.kind} of {info.good}: {batch.last_error or batch.status.value}")
    if s.batch_failures[info.supplier] >= s.max_failures and info.supplier not in s.given_up:
        s.given_up.append(info.supplier)




def _ending(s: ContractState, ctx: StepContext, absorbed: int, terminate) -> Outcome | object:
    """How this round ends before planning batches (CONTINUE: it does not)."""
    if absorbed and not s.fulfilled:
        # A batch finished between taking the pipelines and the read: whether its deliveries are in the read is
        # unknown, so its sample cannot be trusted. Take them again and read again.
        s.busy_until = ctx.clock.now()
        return ContractPhase.PLAN
    if running_children(s):
        return CONTINUE
    if s.fulfilled:
        return terminate(s)
    if not any(s.remaining.values()):
        return ContractPhase.FULFILL  # all delivered: fulfilled even when asked to stop
    return terminate(s) if s.stop_requested else CONTINUE


def _spawn_batches(s: ContractState, ctx: StepContext, new: list[tuple[int, SupplierState]]) -> Outcome:
    for index, batch in new:
        s.batches[batch.actor_id] = Batch(supplier=index, good=batch.good)
    s.spawned_batches += len(new)
    s.busy_until = ctx.clock.now() + s.poll  # plan again after `poll` even if no batch finishes
    return Spawn([batch for _, batch in new], then=ContractPhase.PLAN, wait="any")


def _poll(s: ContractState, ctx: StepContext) -> Outcome:
    """Plan again when a batch finishes, or after `poll`; with no batch running and nothing waiting for a lower
    price, nothing can supply the rest."""
    if not running_children(s) and not s.diverted_units and s.waiting and s.blocked():
        s.busy_until = None
        return ContractPhase.PLAN  # it stops: the next round winds the suppliers down
    if not running_children(s) and not s.waiting and not s.diverted_units:
        raise ContractError(f"cannot supply {s.remaining}: {'; '.join(s.problems[-3:]) or 'no idle supplier'}")
    s.busy_until = ctx.clock.now() + s.poll
    return ContractPhase.PLAN
