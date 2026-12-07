"""
FulfillContract: ship an accepted PROCUREMENT contract's goods to its destinations with one hauler ship. The goods
come from suppliers (actors/supply.py), each with a pickup point; this actor only moves them and delivers them.

The caller provides everything: an accepted contract (`contract_id`) and `suppliers`, a list of supplier states, each
with its `good` and `pickup` set. This actor neither negotiates, accepts nor chooses where goods come from.

Two kinds of supplier, mixed freely:
- **Own ship** (`supplier.ship` set): spawned as a parallel actor (`Spawn(..., wait="any")`) to fill its own hold at
  its pickup point while the hauler does other work. The hauler then flies there, and the goods are transferred
  ship to ship (both docked). The contract claims the supplier ships for its whole run, lending them to each batch,
  so no other actor takes one between batches.
- **Hand-off** (`supplier.ship=None`): the hauler's ship is handed to the supplier (`Call`ed with `ship` set to the
  hauler), which fills the hauler's hold itself, e.g. by buying at its pickup market. No transfer.

How the work is split, per delivery term (in order) and its good:
- Own-ship suppliers produce ahead: units the term still needs that are neither on the hauler, nor on a supplier
  ship, nor in a running batch are shared out to the idle, empty own-ship suppliers of that good, one batch each
  (`units` = how many its ship should hold). A supplier ship whose batch finished holding goods is "ready".
- The hauler delivers when it holds what the term needs, or its hold is full; otherwise it collects from a ready
  supplier ship (the first one in list order); otherwise, for what is not covered by running batches, it is handed
  to the first hand-off supplier of the good; otherwise it waits for a batch to finish.
- A supplier that fails (or ends without the good) is dropped (`supply[i].dropped`) and the others carry on. With no
  supplier left for a good still needed, the contract fails.

Every decision is made by `_next` from the hauler's cargo, the contract's progress and the supplier ships' cargo as
last seen, never from a counter of what we think we did. That makes the non-idempotent calls crash safe: reconcile
(after a restart, or a failed transfer, dock, delivery or fulfill) re-reads the hauler and the contract, and a
supplier ship is re-read before every transfer from it, so a transfer or delivery the server applied unseen shows up
as cargo and `unitsFulfilled`. A supplier batch is saved together with this actor when spawned and keeps its own
crash safety.

While batches run, the hauler's steps are paced by `busy_until` (set to now, so they continue at once, plus the
runner's 1 s margin) and a batch finishing wakes the planner; the finished batches are absorbed by every step.

Fails permanently (ContractError) when the contract is not accepted or not PROCUREMENT, when a good still needed has
no supplier left, or when the hauler's hold is full of other goods. Such a failure is also remembered for a while
(`recently_infeasible`), so the `contract` and `haul_contract` jobs decline instead of starting the same doomed
contract again.
"""
import functools
import math
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, SerializeAsAny, field_validator, model_validator

from actors.fetch import FetchContractState, FetchShipState
from actors.jobs import JOBS, ShipInfo
from actors.supply import SupplierState
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.contracts.contract import Contract, ContractOrder
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Actor, Call, Outcome, Spawn, StepContext
from runtime.clock import Clock
from runtime.leases import contract_lease, ship_lease
from runtime.state import BaseState, Status, finished_sub, newly_finished_children, running_children, state_from_dict

INFEASIBLE_COOLDOWN = timedelta(hours=1)  # how long the contract job declines after an infeasible contract


class ContractError(Exception):
    """The contract cannot be completed with these suppliers. Permanent: retrying cannot help."""


class ContractPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    SAW_CONTRACT = "SAW_CONTRACT"
    WAIT = "WAIT"  # plan again; while batches run, only once one finishes (or `busy_until` passes)
    ARRIVED = "ARRIVED"
    SUPPLIER = "SUPPLIER"
    SAW_SUPPLIER = "SAW_SUPPLIER"
    ORBIT = "ORBIT"  # put the hauler in orbit, like the supplier ship (transfers need the same status)
    DOCK = "DOCK"  # dock the hauler, like the supplier ship
    TRANSFER = "TRANSFER"
    SUPPLIED = "SUPPLIED"
    DELIVER = "DELIVER"
    FULFILL = "FULFILL"


# Phases whose request changes the game. A crash or failure there may have been applied by the server unseen, so
# reconcile re-reads the hauler and the contract first.
MUTATING = frozenset({ContractPhase.ORBIT, ContractPhase.DOCK, ContractPhase.TRANSFER, ContractPhase.DELIVER,
                      ContractPhase.FULFILL})


class SupplySlot(BaseModel):
    """What the contract knows about one of its suppliers (`ContractState.supply[i]` is `suppliers[i]`'s)."""
    batch: str | None = None  # actor id of the running batch (own-ship suppliers)
    batch_units: int = 0  # how many units that batch's ship will hold
    # The supplier ship, as last seen (own-ship suppliers): units of the good on board, where, docked or not.
    stock: int = 0
    location: str | None = None
    nav_status: str | None = None
    dropped: str | None = None  # why this supplier is no longer used
    # Bookkeeping for observability.
    batches: int = 0
    received: int = 0  # units moved into the hauler from this supplier


class ContractState(BaseState):
    kind: Literal["contract"] = "contract"
    phase: ContractPhase = ContractPhase.SHIP
    schema_version: int = 2  # 2: shipping only, with suppliers

    ship: str  # the hauler
    contract_id: str  # an accepted PROCUREMENT contract
    suppliers: list[SerializeAsAny[SupplierState]]  # templates: each has its good and pickup (and maybe a ship)
    supply: list[SupplySlot] = []  # one per supplier, filled in at creation

    # The hauler, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}

    # The contract, as last seen.
    accepted: bool = False
    fulfilled: bool = False
    deliveries: list[ContractOrder] = []
    deadline: datetime | None = None
    on_fulfilled: int = 0

    # This visit: the supplier being worked with, and whether its ship was read since the hauler got here.
    pending: int | None = None
    checked: int | None = None

    # Bookkeeping for observability. Lost for a request that was applied but whose response a crash lost.
    transferred: int = 0
    handed_off: int = 0  # units hand-off suppliers put into the hauler
    delivered: int = 0
    earned: int = 0

    @field_validator("suppliers", mode="before")
    @classmethod
    def _load_suppliers(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [state_from_dict(v) if isinstance(v, dict) else v for v in value]
        return value

    @model_validator(mode="after")
    def _check_suppliers(self) -> "ContractState":
        ships = [s.ship for s in self.suppliers if s.ship is not None]
        if self.ship in ships:
            raise ValueError(f"the hauler {self.ship} cannot also be a supplier ship; use a hand-off supplier")
        if len(set(ships)) != len(ships):
            raise ValueError(f"supplier ships must differ: {ships}")
        if not self.supply:
            self.supply = [SupplySlot(location=s.pickup) for s in self.suppliers]
        if len(self.supply) != len(self.suppliers):
            raise ValueError("supply must have one slot per supplier")
        return self

    def claims(self) -> set[str]:
        claims = {ship_lease(self.ship), contract_lease(self.contract_id)}
        claims.update(ship_lease(s.ship) for s in self.suppliers if s.ship is not None)
        return claims


# --- infeasible contracts (process memory, for the job factory) -------------------------------------------------

@dataclass
class _Infeasible:
    until: datetime
    clock: Clock
    reason: str


_INFEASIBLE: dict[str | None, _Infeasible] = {}  # contract id (None: no usable contract) -> why and until when


def recently_infeasible(contract_id: str | None = None) -> str | None:
    """Why `contract_id` (None: any contract) recently failed as infeasible, or None. Not persisted: after a restart
    only the dispatcher's own backoff for failed jobs applies."""
    for key, entry in list(_INFEASIBLE.items()):
        if entry.clock.now() >= entry.until:
            del _INFEASIBLE[key]
        elif contract_id is None or key == contract_id:
            return entry.reason
    return None


def _step(step):
    """
    Decorator for every step: absorb the batches that finished, run the step, remember a ContractError for the job
    factory, and keep the hauler going while batches run (a phase outcome waits only for `busy_until`, set to now;
    WAIT waits for a batch).
    """
    @functools.wraps(step)
    async def wrapper(s: ContractState, ctx: StepContext) -> Outcome:
        _absorb(s)
        try:
            outcome = await step(s, ctx)
        except ContractError as error:
            _INFEASIBLE[s.contract_id] = _Infeasible(ctx.clock.now() + INFEASIBLE_COOLDOWN, ctx.clock, str(error))
            raise
        if isinstance(outcome, Spawn) or (isinstance(outcome, StrEnum) and outcome is not ContractPhase.WAIT
                                          and running_children(s)):
            s.busy_until = ctx.clock.now()
        return outcome
    return wrapper


# --- pure helpers -------------------------------------------------------------------------------------------------

def _absorb(s: ContractState) -> None:
    """Take in the batches that finished since the last step (`spawned`): their ships' cargo and position."""
    for batch in newly_finished_children(s, SupplierState, allow_failed=True):
        slot = next((x for x in s.supply if x.batch == batch.actor_id), None)
        if slot is None:
            continue
        slot.batch, slot.batch_units = None, 0
        slot.location, slot.nav_status = batch.location or slot.location, batch.nav_status
        if batch.status is not Status.DONE:
            slot.stock = 0
            slot.dropped = f"{batch.kind} {batch.status.lower()}: {batch.last_error}"
        else:
            slot.stock = batch.held
            if batch.held == 0:
                slot.dropped = f"{batch.kind} ended without {batch.good}"


def _see_ship(s: ContractState, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    _see_cargo(s, ship.cargo)


def _see_cargo(s: ContractState, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}


def _see_contract(s: ContractState, contract: Contract) -> None:
    if contract.type != "PROCUREMENT":
        raise ContractError(f"contract {contract.id} is a {contract.type} contract; only PROCUREMENT is supported")
    s.accepted, s.fulfilled = contract.accepted, contract.fulfilled
    s.deliveries = contract.terms.deliver or []
    s.deadline = contract.terms.deadline
    s.on_fulfilled = contract.terms.payment.onFulfilled


def _free(s: ContractState) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


def _open_terms(s: ContractState) -> list[ContractOrder]:
    return [t for t in s.deliveries if t.unitsFulfilled < t.unitsRequired]


def _docked_at(s: ContractState, waypoint: str) -> bool:
    return s.location == waypoint and s.nav_status == "DOCKED"


def _live(s: ContractState, good: str, own_ship: bool) -> list[int]:
    """Indexes of the suppliers of `good` still in use, own-ship or hand-off ones, in list order."""
    return [i for i, sup in enumerate(s.suppliers)
            if sup.good == good and s.supply[i].dropped is None and (sup.ship is not None) == own_ship]


def _covered(s: ContractState, good: str) -> int:
    """Units of `good` on supplier ships or being produced by running batches."""
    return sum(s.supply[i].stock + s.supply[i].batch_units for i in _live(s, good, own_ship=True))


def _running(s: ContractState) -> bool:
    return any(slot.batch is not None for slot in s.supply)


def _batches(s: ContractState) -> list[SupplierState]:
    """New batches for the idle, empty own-ship suppliers, for what the open terms need beyond what is covered."""
    children = []
    for term in _open_terms(s):
        good = term.tradeSymbol
        outstanding = term.unitsRequired - term.unitsFulfilled - s.cargo.get(good, 0) - _covered(s, good)
        idle = [i for i in _live(s, good, own_ship=True) if s.supply[i].batch is None and s.supply[i].stock == 0]
        if outstanding <= 0 or not idle:
            continue
        share = math.ceil(outstanding / len(idle))
        for i in idle:
            units = min(share, outstanding)
            if units <= 0:
                break
            outstanding -= units
            batch = s.suppliers[i].model_copy(update={"actor_id": uuid4().hex, "units": units}, deep=True)
            slot = s.supply[i]
            slot.batch, slot.batch_units = batch.actor_id, units
            slot.batches += 1
            children.append(batch)
    return children


def _travel(s: ContractState, dest: str, dock: bool = True) -> Outcome:
    s.checked = None
    return Call(TravelState(ship=s.ship, dest=dest, dock=dock), then=ContractPhase.ARRIVED)


def _next(s: ContractState) -> Outcome:
    """What to do next, from the hauler's cargo, the contract's progress and the supplier ships as last seen."""
    if s.fulfilled:
        return ContractPhase.WAIT if _running(s) else None  # a batch still running is waited for
    if not s.accepted:
        raise ContractError(f"contract {s.contract_id} is not accepted")
    terms = _open_terms(s)
    if not terms:
        return ContractPhase.FULFILL
    for term in terms:
        good = term.tradeSymbol
        short = term.unitsRequired - term.unitsFulfilled > s.cargo.get(good, 0)
        if short and not _live(s, good, own_ship=True) and not _live(s, good, own_ship=False):
            dropped = [s.supply[i].dropped for i, sup in enumerate(s.suppliers) if sup.good == good]
            raise ContractError(f"no supplier left for {good}" + (f" ({'; '.join(dropped)})" if dropped else ""))
    batches = _batches(s)
    if batches:
        return Spawn(batches, then=ContractPhase.WAIT, wait="any")

    term = terms[0]
    good, dest = term.tradeSymbol, term.destinationSymbol
    need = term.unitsRequired - term.unitsFulfilled
    held, free = s.cargo.get(good, 0), _free(s)
    if held >= need or (held > 0 and free == 0):
        return ContractPhase.DELIVER if _docked_at(s, dest) else _travel(s, dest)
    if free <= 0:
        raise ContractError(f"{s.ship}'s hold is full of other goods ({s.cargo}); no room for {good}")

    ready = [i for i in _live(s, good, own_ship=True) if s.supply[i].batch is None and s.supply[i].stock > 0]
    if ready:
        here = [i for i in ready if s.supply[i].location == s.location]
        i = s.pending = (here or ready)[0]
        slot = s.supply[i]
        if s.location != slot.location or s.nav_status == "IN_TRANSIT":
            return _travel(s, slot.location, dock=slot.nav_status != "IN_ORBIT")  # meet it as it is: miners orbit
        if s.checked != i:
            return ContractPhase.SUPPLIER  # read its ship: what it holds now, where, docked or not
        if slot.nav_status != s.nav_status:
            return ContractPhase.ORBIT if slot.nav_status == "IN_ORBIT" else ContractPhase.DOCK
        return ContractPhase.TRANSFER

    uncovered = need - held - _covered(s, good)
    hand_off = _live(s, good, own_ship=False)
    if uncovered > 0 and hand_off:
        i = s.pending = hand_off[0]
        s.checked = None
        supplier = s.suppliers[i].model_copy(
            update={"actor_id": uuid4().hex, "ship": s.ship, "units": held + min(uncovered, free)}, deep=True)
        return Call(supplier, then=ContractPhase.SUPPLIED)
    if _running(s):
        return ContractPhase.WAIT
    raise ContractError(f"no supplier can provide the {uncovered} {good} still needed")  # pragma: no cover


def _term_numbers(s: ContractState) -> tuple[str, int]:
    """The open term's good and units still to deliver."""
    term = _open_terms(s)[0]
    return term.tradeSymbol, term.unitsRequired - term.unitsFulfilled


# --- steps --------------------------------------------------------------------------------------------------------

@_step
async def fetch_ship(s: ContractState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.ship), then=ContractPhase.SAW_SHIP)


@_step
async def saw_ship(s: ContractState, ctx: StepContext) -> Outcome:
    _see_ship(s, finished_sub(s, FetchShipState).result)
    s.checked = None
    return Call(FetchContractState(contract_id=s.contract_id), then=ContractPhase.SAW_CONTRACT)


@_step
async def saw_contract(s: ContractState, ctx: StepContext) -> Outcome:
    _see_contract(s, finished_sub(s, FetchContractState).result)
    return _next(s)


@_step
async def wait(s: ContractState, ctx: StepContext) -> Outcome:
    return _next(s)


@_step
async def arrived(s: ContractState, ctx: StepContext) -> Outcome:
    trip = finished_sub(s, TravelState)
    s.location, s.nav_status, s.checked = trip.dest, trip.nav_status, None
    s.cargo.pop("FUEL", None)  # the trip may have bought FUEL into the hold and used it: take its last count
    if trip.cargo_fuel:
        s.cargo["FUEL"] = trip.cargo_fuel
    return _next(s)


@_step
async def fetch_supplier(s: ContractState, ctx: StepContext) -> Outcome:
    return Call(FetchShipState(ship=s.suppliers[s.pending].ship), then=ContractPhase.SAW_SUPPLIER)


@_step
async def saw_supplier(s: ContractState, ctx: StepContext) -> Outcome:
    ship = finished_sub(s, FetchShipState).result
    slot, good = s.supply[s.pending], s.suppliers[s.pending].good
    slot.stock = next((item.units for item in ship.cargo.inventory if item.symbol == good), 0)
    slot.location, slot.nav_status = ship.nav.waypointSymbol, ship.nav.status
    if ship.nav.status == "IN_TRANSIT":
        slot.location = ship.nav.route.destination.symbol
    s.checked = s.pending
    return _next(s)


@_step
async def orbit(s: ContractState, ctx: StepContext) -> Outcome:
    nav = (await ctx.api.fleet.orbit(s.ship)).nav
    s.location, s.nav_status = nav.waypointSymbol, nav.status
    return _next(s)


@_step
async def dock(s: ContractState, ctx: StepContext) -> Outcome:
    nav = (await ctx.api.fleet.dock(s.ship)).nav
    s.location, s.nav_status = nav.waypointSymbol, nav.status
    return _next(s)


@_step
async def transfer(s: ContractState, ctx: StepContext) -> Outcome:
    good, need = _term_numbers(s)
    slot = s.supply[s.pending]
    units = min(slot.stock, _free(s), need - s.cargo.get(good, 0))
    result = await ctx.api.fleet.transfer(s.suppliers[s.pending].ship, good, units, s.ship)
    slot.stock = next((item.units for item in result.cargo.inventory if item.symbol == good), 0)
    _see_cargo(s, result.targetCargo)
    slot.received += units
    s.transferred += units
    return _next(s)


@_step
async def supplied(s: ContractState, ctx: StepContext) -> Outcome:
    supplier = finished_sub(s, SupplierState, allow_failed=True)
    slot, before = s.supply[s.pending], s.cargo.get(supplier.good, 0)
    if supplier.status is not Status.DONE:
        slot.dropped = f"{supplier.kind} {supplier.status.lower()}: {supplier.last_error}"
        return ContractPhase.SHIP  # it may have changed the hauler's cargo or position: read it again
    s.location, s.nav_status, s.system = supplier.location, supplier.nav_status, supplier.system or s.system
    s.cargo_capacity, s.cargo = supplier.cargo_capacity, dict(supplier.cargo)
    gained = supplier.held - before
    if gained <= 0:
        slot.dropped = f"{supplier.kind} added no {supplier.good}"
    slot.received += max(0, gained)
    s.handed_off += max(0, gained)
    return _next(s)


@_step
async def deliver(s: ContractState, ctx: StepContext) -> Outcome:
    good, need = _term_numbers(s)
    units = min(need, s.cargo.get(good, 0))
    result = await ctx.api.contracts.deliver(s.contract_id, s.ship, good, units)
    _see_contract(s, result.contract)
    _see_cargo(s, result.cargo)
    s.delivered += units
    return _next(s)


@_step
async def fulfill(s: ContractState, ctx: StepContext) -> Outcome:
    result = await ctx.api.contracts.fulfill(s.contract_id)
    s.accepted, s.fulfilled = result.contract.accepted, result.contract.fulfilled
    s.earned += s.on_fulfilled
    return _next(s)


class FulfillContract(Actor[ContractState]):
    State = ContractState
    steps = {
        ContractPhase.SHIP: fetch_ship,
        ContractPhase.SAW_SHIP: saw_ship,
        ContractPhase.SAW_CONTRACT: saw_contract,
        ContractPhase.WAIT: wait,
        ContractPhase.ARRIVED: arrived,
        ContractPhase.SUPPLIER: fetch_supplier,
        ContractPhase.SAW_SUPPLIER: saw_supplier,
        ContractPhase.ORBIT: orbit,
        ContractPhase.DOCK: dock,
        ContractPhase.TRANSFER: transfer,
        ContractPhase.SUPPLIED: supplied,
        ContractPhase.DELIVER: deliver,
        ContractPhase.FULFILL: fulfill,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, ContractError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: ContractState, ctx: StepContext) -> None:
        """
        A finished sub-actor (a fetch, a trip or a hand-off supplier) waiting to be consumed is the truth already,
        and the read-only phases change nothing (this actor holds the ships and the contract). After a mutating
        phase the server may have applied the request unseen: start over from SHIP, which re-reads the hauler and
        the contract. A supplier ship is read again before the next transfer from it. A reconcile clears
        `busy_until`; while batches run, set it again so the hauler does not wait for one.
        """
        s.checked = None
        if running_children(s):
            s.busy_until = ctx.clock.now()
        if s.sub is not None or s.phase not in MUTATING:
            return
        s.phase = ContractPhase.SHIP


# --- the `haul_contract` job (actors/jobs.py; the planning `contract` job is in actors/contract_plan.py) ----------

def haul_contract_job(ship: ShipInfo, params: dict[str, Any]) -> ContractState | None:
    """
    Ship an accepted procurement contract with this ship as the hauler. Params: `contract_id` (required) and
    `suppliers` (required): a list of supplier states as JSON (each with `kind`, `good`, `pickup` and, for an
    own-ship supplier, `ship`). Declines ships without a hold, ships that are one of the suppliers, and, for
    INFEASIBLE_COOLDOWN after the contract failed as infeasible, every ship. Other failures are left to the
    dispatcher's backoff.
    """
    contract_id, suppliers = params.get("contract_id"), params.get("suppliers")
    if ship.cargo_capacity <= 0 or not contract_id or not suppliers:
        return None
    if any(isinstance(sup, dict) and sup.get("ship") == ship.symbol for sup in suppliers):
        return None
    if recently_infeasible(contract_id) is not None:
        return None
    return ContractState(ship=ship.symbol, contract_id=contract_id, suppliers=suppliers)


JOBS.register("haul_contract", haul_contract_job,
              "haul an accepted PROCUREMENT contract's goods from its suppliers to the destinations "
              "(params: contract_id, suppliers)")
