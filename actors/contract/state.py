"""FulfillContract's state, and the memory of contracts found infeasible."""
import functools
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, SerializeAsAny, field_validator

from actors.contract.hooks import ContractHooks
from actors.supply import SupplierState
from runtime.actor import Outcome, StepContext
from runtime.clock import Clock
from runtime.leases import contract_lease, ship_lease
from runtime.parts import load_state
from runtime.state import BaseState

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


class ContractState(ContractHooks, BaseState):
    kind: Literal["contract"] = "contract"
    phase: ContractPhase = ContractPhase.SHIPS
    schema_version: int = 2  # 2: supplied by suppliers (1 bought and delivered itself)

    contract_id: str  # an accepted PROCUREMENT contract
    suppliers: list[SerializeAsAny[SupplierState]]  # templates, one good each
    poll: timedelta = DEFAULT_POLL
    max_failures: int = 3  # failed batches of one supplier in a row (without a delivery) before it is given up
    burn: bool = False  # the drop-offs' trips (DeliverContract) may fly BURN hops
    time_value: float | None = None  # the drop-offs' trips' value of time, credits/s

    holds: dict[str, int] = {}  # ship -> cargo capacity
    # The contract, as last seen.
    fulfilled: bool = False
    remaining: dict[str, int] = {}  # good -> units still to deliver
    on_fulfilled: int = 0
    sampled: dict[str, int] = {}  # good -> pipelines of its running batches, taken before the last read
    sampled_at: dict[str, int] = {}  # market and good (`trade_lease`) -> pipelines of its limited buyers there
    waiting: dict[str, str] = {}  # good -> why some of it was not sent in the last round (impact.py)

    batches: dict[str, Batch] = {}  # running batches by actor id
    batch_failures: dict[int, int] = {}  # supplier index -> failed batches in a row
    given_up: list[int] = []
    problems: list[str] = []
    stop_requested: bool = False  # set by `stop_contract`: send nothing more, wind the suppliers down
    diverted: list[str] = []  # extraction operations carrying units for it: what they still owe counts as pipeline
    diverted_units: int = 0  # as of the last planning round (progress.py)
    leaving: list[str] = []  # buyers taken out while a batch of theirs runs: no new batch; then `gone`
    gone: list[str] = []  # buyers that left: their suppliers are never used again, nor wound down
    terminated: list[str] = []  # the suppliers' terminate batches (actor ids)

    # Bookkeeping, from finished batches.
    spawned_batches: int = 0
    started: list[int] = []  # suppliers (indexes) that have run a batch
    acquired: int = 0
    delivered: int = 0
    left: int = 0  # units left aboard supplier ships
    earned: int = 0
    # Recomputed every planning round (runtime/state/progress.py): a round that only re-plans is no progress.
    progress_ignores: ClassVar[frozenset[str]] = frozenset({"waiting", "sampled", "sampled_at", "diverted_units"})

    @field_validator("suppliers", mode="before")
    @classmethod
    def _load_suppliers(cls, value: Any) -> Any:
        return [load_state(v) for v in value] if isinstance(value, list) else value

    def progress_note(self) -> str | None:
        return "; ".join(self.waiting.values()) or None

    def claims(self) -> set[str]:
        claims = {contract_lease(self.contract_id)}
        claims.update(ship_lease(ship) for supplier in self.suppliers for ship in supplier.ships()
                      if ship not in self.gone and not self.finished)  # a finished haul commands no ship
        return claims

    def out(self, supplier_index: int) -> bool:
        """Whether a buyer of this supplier left or is leaving: the supplier starts no more batches."""
        return bool(set(self.suppliers[supplier_index].ships()) & {*self.leaving, *self.gone})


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
            if s.remembers_infeasible:
                remember_infeasible(s.contract_id, ctx, str(error))
            raise
    return wrapper
