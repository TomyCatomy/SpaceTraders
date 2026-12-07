"""
FulfillContract: complete an accepted PROCUREMENT contract with the suppliers it is given. It moves nothing itself:
each supplier (actors/supply.py) runs from the good's source to the contract, where its drop-off (DeliverContract,
actors/deliver.py) delivers. This actor only decides how much each supplier should move, and fulfills at the end.

`ContractState(contract_id, suppliers)`: `suppliers` are supplier templates (`DirectTradeSupplierState`,
`MultiStepSupplierState`, ...), each for one good. The contract claims every supplier ship for its whole run and
lends them to its batches; a ship may serve several suppliers (one batch at a time).

1. Read every ship once (their cargo capacity caps a batch: `SupplierState.capacity`).
2. Plan, in rounds: take the `pipeline` each running batch reports, then read the contract (fresh). Per good:
   `uncovered` = units still needed - the batches' pipelines. If positive, it is shared out over the idle suppliers
   of the good (none of their ships in a running batch), each batch capped by what it can carry, and the batches are
   spawned (`Spawn(wait="any")`), each a copy of its template with `units` (its cap), `holds`, and `dropoff`: a
   `DeliverContractState` for the good. If negative, running batches of the good are cut (`cut_supply`): the good
   stops flowing at once (what is aboard still goes on).
3. Plan again whenever a batch finishes, or after `poll`. When nothing is needed any more and no batch runs, fulfill.
4. Wind down: one batch per supplier that ran, with `prepare` TERMINATE (each ship once), so every supplier ship runs
   its `terminate` part (e.g. sells what is left aboard); then DONE. `stop_contract` (a `Supervisor.update` change)
   gets there early: nothing new is sent, running batches are cut to what they have, and once they finish the
   suppliers wind down; the contract ends DONE, fulfilled only if everything was delivered by then.

Pipelines are taken before the contract is read, so a delivery in between counts twice (in the pipeline and in the
contract): the plan errs on acquiring too little, never too much, and catches up next round.

A batch that fails (or is cancelled) counts against its supplier; after `max_failures` in a row without a delivery
the supplier is given up. With every supplier of a good still needed given up, the contract fails (ContractError).

Crash safety: batches are saved with this actor when spawned (`Spawn`) and keep their own crash safety; every plan
comes from the contract as read and the batches' own reports, never from counts of what this actor did. Fulfilling,
if its response was lost, shows as `fulfilled` on the next read. Fails permanently (ContractError) when the contract is
not PROCUREMENT or not accepted, a good has no supplier left, or a supplier ship does not exist. Such a failure is
also remembered for a while (`recently_infeasible`), so the `contract` job declines instead of starting it again.
"""
import asyncio
import functools
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, SerializeAsAny, field_validator

from actors.cyclical import Prepare
from actors.deliver import DeliverContractState
from actors.fetch import FetchContractState, FetchShipsState
from actors.supply import WAKE, SupplierState, cut_supply
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.contracts.contract import Contract
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.clock import Clock
from runtime.leases import contract_lease, ship_lease
from runtime.parts import apply_to_parts, load_state
from runtime.state import BaseState, Status, finished_children, finished_sub, newly_finished_children, running_children
from runtime.writeback import note_response

INFEASIBLE_COOLDOWN = timedelta(hours=1)  # how long the contract job declines after an infeasible contract
DEFAULT_POLL = timedelta(minutes=5)  # plan again this often while batches run (a finishing batch wakes it sooner)


class ContractError(Exception):
    """The contract cannot be completed with these suppliers. Permanent: retrying cannot help."""


class ContractPhase(StrEnum):
    SHIPS = "SHIPS"
    SAW_SHIPS = "SAW_SHIPS"
    PLAN = "PLAN"  # absorb finished batches, take the pipelines, read the contract
    SAW_CONTRACT = "SAW_CONTRACT"
    FULFILL = "FULFILL"
    TERMINATED = "TERMINATED"  # the suppliers' terminate batches have finished


class Batch(BaseModel):
    """A running batch: which supplier it is a copy of, and its good."""
    supplier: int
    good: str


class ContractState(BaseState):
    kind: Literal["contract"] = "contract"
    phase: ContractPhase = ContractPhase.SHIPS
    schema_version: int = 2  # 2: supplied by suppliers (1 bought and delivered itself)

    contract_id: str  # an accepted PROCUREMENT contract
    suppliers: list[SerializeAsAny[SupplierState]]  # templates, one good each
    poll: timedelta = DEFAULT_POLL
    max_failures: int = 3  # failed batches of one supplier in a row (without a delivery) before it is given up

    holds: dict[str, int] = {}  # ship -> cargo capacity
    # The contract, as last seen.
    fulfilled: bool = False
    remaining: dict[str, int] = {}  # good -> units still to deliver
    on_fulfilled: int = 0
    sampled: dict[str, int] = {}  # good -> pipelines of its running batches, taken before the last read

    batches: dict[str, Batch] = {}  # running batches by actor id
    batch_failures: dict[int, int] = {}  # supplier index -> failed batches in a row
    given_up: list[int] = []
    problems: list[str] = []
    stop_requested: bool = False  # set by `stop_contract`: send nothing more, wind the suppliers down
    terminated: list[str] = []  # the suppliers' terminate batches (actor ids)

    # Bookkeeping, from finished batches.
    spawned_batches: int = 0
    started: list[int] = []  # suppliers (indexes) that have run a batch
    acquired: int = 0
    delivered: int = 0
    left: int = 0  # units left aboard supplier ships
    earned: int = 0

    @field_validator("suppliers", mode="before")
    @classmethod
    def _load_suppliers(cls, value: Any) -> Any:
        return [load_state(v) for v in value] if isinstance(value, list) else value

    def claims(self) -> set[str]:
        claims = {contract_lease(self.contract_id)}
        claims.update(ship_lease(ship) for supplier in self.suppliers for ship in supplier.ships())
        return claims


# --- infeasible contracts (process memory, for the job factory) -------------------------------------------------

@dataclass
class _Infeasible:
    until: datetime
    clock: Clock
    reason: str


_INFEASIBLE: dict[str | None, _Infeasible] = {}  # contract id -> why and until when


def recently_infeasible(contract_id: str | None = None) -> str | None:
    """Why `contract_id` (None: any contract) recently failed as infeasible, or None. Not persisted: after a restart
    only the dispatcher's own backoff for failed jobs applies."""
    for key, entry in list(_INFEASIBLE.items()):
        if entry.clock.now() >= entry.until:
            del _INFEASIBLE[key]
        elif contract_id is None or key == contract_id:
            return entry.reason
    return None


def remember_infeasible(contract_id: str | None, ctx: StepContext, reason: str) -> None:
    """Remember why `contract_id` (None: no contract could be found) failed as infeasible."""
    _INFEASIBLE[contract_id] = _Infeasible(ctx.clock.now() + INFEASIBLE_COOLDOWN, ctx.clock, reason)


def _remembers_infeasible(step):
    """Step decorator: remember a ContractError for the job factory, then let it fail the step as usual."""
    @functools.wraps(step)
    async def wrapper(s: Any, ctx: StepContext) -> Outcome:
        try:
            return await step(s, ctx)
        except ContractError as error:
            remember_infeasible(s.contract_id, ctx, str(error))
            raise
    return wrapper


# --- planning -------------------------------------------------------------------------------------------------------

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


# --- steps ------------------------------------------------------------------------------------------------------------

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
