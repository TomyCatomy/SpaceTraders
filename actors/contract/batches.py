"""Sizing supplier batches to what is still needed, cutting them, and winding them down."""
import math
from uuid import uuid4

from actors.contract.state import ContractError, ContractPhase, ContractState
from actors.cyclical import Prepare
from actors.deliver import DeliverContractState
from actors.supply import WAKE, SupplierState, cut_supply
from models.contracts.contract import Contract
from runtime.actor import Outcome, Spawn, StepContext
from runtime.parts import apply_to_parts
from runtime.state import BaseState, Status, newly_finished_children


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
        if info is None:
            continue
        s.acquired += batch.acquired
        s.delivered += batch.dropped
        s.left += batch.left
        if batch.dropped > 0:
            s.batch_failures[info.supplier] = 0
        if batch.status is not Status.DONE:
            s.batch_failures[info.supplier] = s.batch_failures.get(info.supplier, 0) + 1
            s.problems.append(f"{batch.kind} of {info.good}: {batch.last_error or batch.status.value}")
            if s.batch_failures[info.supplier] >= s.max_failures and info.supplier not in s.given_up:
                s.given_up.append(info.supplier)
    return len(finished)


def _batch(s: ContractState, index: int, units: int) -> SupplierState:
    template = s.suppliers[index]
    holds = {ship: s.holds.get(ship, 0) for ship in template.ships()}
    dropoff = DeliverContractState(contract_id=s.contract_id, good=template.good)
    prepare = Prepare.RESET if index in s.started else Prepare.INIT  # a supplier's first batch initializes
    if index not in s.started:
        s.started.append(index)
    return template.model_copy(deep=True, update={"actor_id": uuid4().hex, "units": units, "pipeline": units,
                                                  "holds": holds, "dropoff": dropoff, "prepare": prepare})


def _plan(s: ContractState) -> tuple[list[tuple[int, SupplierState]], dict[str, int]]:
    """New batches (supplier index, batch) for the uncovered units of each good, and the excess per good where more
    is flowing than still needed."""
    new: list[tuple[int, SupplierState]] = []
    excess: dict[str, int] = {}
    busy = {ship for info in s.batches.values() for ship in s.suppliers[info.supplier].ships()}
    for good, remaining in s.remaining.items():
        uncovered = remaining - s.sampled.get(good, 0)
        if uncovered < 0:
            excess[good] = -uncovered
        if uncovered <= 0:
            continue
        candidates = [i for i, supplier in enumerate(s.suppliers) if supplier.good == good and i not in s.given_up]
        if not candidates and not any(info.good == good for info in s.batches.values()):
            why = f" (given up: {'; '.join(s.problems[-3:])})" if s.problems else ""
            raise ContractError(f"no supplier left for {good}{why}")
        idle: list[int] = []  # suppliers that can start now, no two sharing a ship; lately failed ones last
        for i in sorted(candidates, key=lambda i: s.batch_failures.get(i, 0)):
            ships = set(s.suppliers[i].ships())
            if not ships & busy and not any(ships & set(s.suppliers[j].ships()) for j in idle):
                idle.append(i)
        share = math.ceil(uncovered / len(idle)) if idle else 0
        for i in idle:
            if uncovered <= 0:
                break
            capacity = s.suppliers[i].capacity(s.holds)
            units = min(share, uncovered, capacity if capacity > 0 else share)
            new.append((i, _batch(s, i, units)))
            busy.update(s.suppliers[i].ships())
            uncovered -= units
    return new, excess


def _cuts(s: ContractState, ctx: StepContext, excess: dict[str, int]) -> list:
    """`cut_supply` changes that take `excess` units of each good off the running batches' caps, latest first."""
    changes = []
    for batch_id in reversed(list(s.batches)):
        good = s.batches[batch_id].good
        live = ctx.supervisor.get(batch_id)
        if excess.get(good, 0) <= 0 or not isinstance(live, SupplierState) or live.finished or live.units <= 0:
            continue
        cut = min(excess[good], live.units)
        excess[good] -= cut
        changes.append(ctx.supervisor.update(batch_id, cut_supply(live.units - cut)))
    return changes


def _terminate(s: ContractState) -> Outcome:
    """Wind down: one TERMINATE batch per supplier that ran (each ship once; a supplier sharing a ship with an earlier
    one is left out), so every ship runs its `terminate` part. Then DONE."""
    batches, ships = [], set()
    for index in s.started:
        template = s.suppliers[index]
        if ships & set(template.ships()):
            continue
        ships |= set(template.ships())
        batches.append(template.model_copy(deep=True, update={"actor_id": uuid4().hex, "units": 0, "pipeline": 0,
                                                              "prepare": Prepare.TERMINATE}))
    if not batches:
        return None
    s.terminated = [b.actor_id for b in batches]
    return Spawn(batches, then=ContractPhase.TERMINATED)


def stop_contract(state: BaseState) -> None:
    """A `Supervisor.update` change, for the contract actor or a tree holding it (e.g. PlanContract): send nothing
    more. Running batches are cut to what they have, and once they finish every supplier ship runs its `terminate`
    part; the contract is then DONE (fulfilled only if it already was)."""
    def stop(node: BaseState) -> None:
        if not node.stop_requested:
            node.stop_requested = True
            if node.sub is None:
                node.busy_until = WAKE
    apply_to_parts(ContractState, stop)(state)
