"""
Suppliers: actors that get a good from where it comes from to where it is used, and the pieces they are built from.

**The supplier interface** (`SupplierState`). A supplier moves one `good`, from its source to its drop-off, in one
batch of at most `units` units (the consumer's cap). `dropoff` is what happens to the good at the end of the line: a
`DropOffState` (below) that the supplier `Call`s with the ship holding the good. The consumer (FulfillContract,
actors/contract.py) sets `units` and `dropoff` on a copy of the supplier template for each batch it spawns.

While it runs a supplier reports `pipeline`: the units it has acquired or will still acquire and has not dropped off
yet. The consumer adds up the pipelines of the running batches and stops acquiring a good once they cover what is
still needed. It may also lower a running batch's cap at once with `cut_supply(units)` (a `Supervisor.update`
change): acquisition stops at the new cap (what is already aboard still goes on). A pipeline errs high, never low:
the consumer acquires too little rather than too much, and catches up when a batch finishes.

`dropped` (units the drop-off took), `acquired` (units the supplier acquired) and `left` (units of the good still
aboard its ships at the end) report what a finished batch did.

**The drop-off interface** (`DropOffState`): "do Y with the good on this ship". It has a `ship` (set by whoever calls
it), a `good`, `max_units` (None: as many as it takes), and reports `dropped` and `cargo` (the ship's hold at the
end). DeliverContract (actors/deliver.py) delivers to a contract; storage drop-offs and sales can follow.

**Acquisition** (`AcquireState`): "get `units` more of `good` into this ship's hold at `at`". It reports `held`
(units of the good aboard) and `gained` (units it added). `units` may be lowered while it runs (`cut_supply`).
- `BuyGood` (`BuyGoodState`, kind `acquire_buy`): buy at the market at `at`.
- `MineGood` (`MineGoodState`, kind `acquire_mine`, actors/mining.py): extract at the asteroid at `at`.

**Every actor a supplier runs for a ship is a cyclical actor** (`CyclicalState`, actors/cyclical.py): one cycle per
batch, its task ending with the drop-off (Y) where the ship carries the good to the end of the line. The consumer
sets the supplier's `prepare` flag, which the supplier passes on: INIT on a supplier's first batch, RESET on the
next ones, and TERMINATE once no more is needed (a batch that only runs each ship's `terminate` part: no
acquisition, no drop-off). What the parts are is up to whoever builds the supplier (actors/contract_plan.py).

**DirectTradeSupplier** (`DirectTradeSupplierState`, kind `direct_trade_supply`): one ship, one cyclical actor whose
task is a `SequenceState` of buying the good at `market` (`BuyGoodState`) and the drop-off; its `init`, `reset` and
`terminate` parts are the supplier's own fields. MultiStepSupplier (actors/multi_step.py) chains ships.

Crash safety: an acquisition fixes `start_held` at its first read of the ship, and every decision compares the cargo
as last read with `start_held + units`, never a counter; reconcile re-reads the ship after a failed or lost request,
so a purchase applied unseen shows as cargo and is not repeated.
"""
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Callable, Literal

from pydantic import SerializeAsAny, field_validator

from actors.cyclical import CyclicalState, Prepare
from actors.fetch import FetchMarketState, FetchShipState
from actors.sequence import SequenceState
from actors.travel import TravelState
from client.errors import is_permanent_error
from client.scheduler import Priority
from models.fleet.ship import Ship, ShipCargo
from runtime.actor import Actor, Call, Outcome, StepContext
from runtime.leases import ship_lease
from runtime.parts import for_each_part, load_state, result_nodes
from runtime.state import BaseState, finished_sub
from runtime.writeback import note_response

WAKE = datetime(2000, 1, 1, tzinfo=UTC)  # a `busy_until` long past: a waiting actor steps at once


class SupplyError(Exception):
    """The supplier cannot provide the good. Permanent: retrying cannot help."""




# --- the drop-off interface ---------------------------------------------------------------------------------------

class DropOffState(BaseState):
    """
    Base of every drop-off ("do Y with the good on this ship"); subclasses declare `kind` and `phase`. The caller
    sets `ship` (and may set `max_units`); a DONE drop-off reports `dropped` and the ship's `cargo`.
    """
    ship: str | None = None
    good: str
    max_units: int | None = None  # at most this many units; None: as many as it takes and the ship holds

    dropped: int = 0  # units it took (lost for a request whose response a crash lost)
    cargo: dict[str, int] = {}  # the ship's hold, as last seen

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()


# --- acquisition --------------------------------------------------------------------------------------------------

class AcquireState(BaseState):
    """
    Base of every acquisition ("get `units` more of `good` into `ship`'s hold at `at`"); subclasses declare `kind`
    and `phase`. Done when it gained `units`, or the hold is full. Reports `held`, `gained` and where the ship is.
    """
    ship: str | None = None  # set by whoever calls it
    good: str
    at: str  # where the good is acquired: a market, an asteroid
    units: int  # how many more units to get (may be lowered while it runs: `cut_supply`)

    start_held: int | None = None  # units of `good` aboard at the first read of the ship; fixed
    held: int = 0
    # The ship, as last seen. While in transit, `location` is where it is going.
    system: str | None = None
    location: str | None = None
    nav_status: str | None = None
    cargo_capacity: int = 0
    cargo: dict[str, int] = {}

    @property
    def gained(self) -> int:
        return 0 if self.start_held is None else max(0, self.held - self.start_held)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)} if self.ship is not None else set()


def see_ship(s: AcquireState | Any, ship: Ship) -> None:
    nav = ship.nav
    s.system, s.location, s.nav_status = nav.systemSymbol, nav.waypointSymbol, nav.status
    if nav.status == "IN_TRANSIT":
        s.location = nav.route.destination.symbol
    see_cargo(s, ship.cargo)


def see_cargo(s: AcquireState | Any, cargo: ShipCargo) -> None:
    s.cargo_capacity = cargo.capacity
    s.cargo = {item.symbol: item.units for item in cargo.inventory}
    s.held = s.cargo.get(s.good, 0)


def free_room(s: AcquireState | Any) -> int:
    return s.cargo_capacity - sum(s.cargo.values())


def acquired_enough(s: AcquireState) -> bool:
    """Gained `units`, or the hold is full."""
    return s.held >= s.start_held + s.units or free_room(s) <= 0


# --- BuyGood ------------------------------------------------------------------------------------------------------

class BuyPhase(StrEnum):
    SHIP = "SHIP"
    SAW_SHIP = "SAW_SHIP"
    ARRIVED = "ARRIVED"
    MARKET = "MARKET"
    SAW_MARKET = "SAW_MARKET"
    BUY = "BUY"


class BuyGoodState(AcquireState):
    """
    Buy `units` of `good` at the market at `at`: read the ship (fresh), travel there (docked), read the market
    (fresh: prices are only shown while a ship is there), buy in transactions of at most `tradeVolume`. Ends docked
    at the market. Fails (SupplyError) when the good is not for sale there, costs more than `max_unit_price`, or the
    hold is full of other goods before anything was bought.
    """
    kind: Literal["acquire_buy"] = "acquire_buy"
    phase: BuyPhase = BuyPhase.SHIP

    max_unit_price: int | None = None
    # This visit to the market: cleared on every read of the ship.
    price: int | None = None
    trade_volume: int | None = None

    bought: int = 0  # bookkeeping (lost for a purchase whose response a crash lost)
    spent: int = 0


def _buy_next(s: BuyGoodState) -> Outcome:
    if acquired_enough(s):
        if s.gained == 0 and s.units > 0:
            raise SupplyError(f"{s.ship}'s hold is full ({s.cargo}); no room for {s.good}")
        return None
    if s.location != s.at or s.nav_status != "DOCKED":
        return Call(TravelState(ship=s.ship, dest=s.at, dock=True), then=BuyPhase.ARRIVED)
    return BuyPhase.MARKET if s.price is None else BuyPhase.BUY


async def buy_fetch_ship(s: BuyGoodState, ctx: StepContext) -> Outcome:
    if s.ship is None:
        raise SupplyError(f"no ship to buy {s.good} with")
    return Call(FetchShipState(ship=s.ship), then=BuyPhase.SAW_SHIP)


async def buy_saw_ship(s: BuyGoodState, ctx: StepContext) -> Outcome:
    see_ship(s, finished_sub(s, FetchShipState).result)
    s.price = s.trade_volume = None
    if s.start_held is None:
        s.start_held = s.held
    return _buy_next(s)


async def buy_arrived(s: BuyGoodState, ctx: StepContext) -> Outcome:
    finished_sub(s, TravelState)
    return BuyPhase.SHIP  # the trip may have left FUEL in the hold: count the room from a fresh read


async def buy_fetch_market(s: BuyGoodState, ctx: StepContext) -> Outcome:
    return Call(FetchMarketState(system=s.system, waypoint=s.at), then=BuyPhase.SAW_MARKET)


async def buy_saw_market(s: BuyGoodState, ctx: StepContext) -> Outcome:
    market = finished_sub(s, FetchMarketState).result
    trade = next((g for g in market.tradeGoods or [] if g.symbol == s.good and g.type != "IMPORT"), None)
    if trade is None:
        raise SupplyError(f"{s.good} is not for sale at {s.at}")
    if s.max_unit_price is not None and trade.purchasePrice > s.max_unit_price:
        raise SupplyError(f"{s.good} costs {trade.purchasePrice} at {s.at}, above the limit {s.max_unit_price}")
    s.price, s.trade_volume = trade.purchasePrice, trade.tradeVolume
    return _buy_next(s)


async def buy_purchase(s: BuyGoodState, ctx: StepContext) -> Outcome:
    units = min(s.trade_volume, s.start_held + s.units - s.held, free_room(s))
    result = await ctx.api.fleet.purchase(s.ship, s.good, units)
    note_response(ctx, s.ship, result)
    see_cargo(s, result.cargo)
    s.bought += result.transaction.units
    s.spent += result.transaction.totalPrice
    return _buy_next(s)


class BuyGood(Actor[BuyGoodState]):
    State = BuyGoodState
    steps = {
        BuyPhase.SHIP: buy_fetch_ship,
        BuyPhase.SAW_SHIP: buy_saw_ship,
        BuyPhase.ARRIVED: buy_arrived,
        BuyPhase.MARKET: buy_fetch_market,
        BuyPhase.SAW_MARKET: buy_saw_market,
        BuyPhase.BUY: buy_purchase,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)

    @staticmethod
    async def reconcile(s: BuyGoodState, ctx: StepContext) -> None:
        """A purchase may have been applied unseen: re-read the ship (`start_held` stays, so nothing is bought
        twice)."""
        if s.sub is None and s.phase is BuyPhase.BUY:
            s.phase = BuyPhase.SHIP


# --- the supplier interface ---------------------------------------------------------------------------------------

class SupplierState(BaseState):
    """
    Base of every supplier (subclasses declare `kind` and `phase`, and implement `ships`, `capacity` and `cut`).
    The consumer sets `units` (the batch's cap), `dropoff` and the starting `pipeline` on each batch.
    """
    good: str
    units: int = 0  # acquire at most this many units in this batch
    dropoff: SerializeAsAny[DropOffState] | None = None  # the end of the line; `ship` is filled in when it is called
    holds: dict[str, int] = {}  # cargo capacity of its ships, if known (set by the consumer)
    prepare: Prepare = Prepare.RESET  # for its cyclical actors: INIT on a supplier's first batch (set by the consumer)

    pipeline: int = 0  # reported: units acquired or still to acquire, not yet dropped off (errs high)
    acquired: int = 0
    dropped: int = 0
    left: int = 0  # units of the good its ships still held when it finished

    @field_validator("dropoff", mode="before")
    @classmethod
    def _load_dropoff(cls, value: Any) -> Any:
        return load_state(value)

    def ships(self) -> list[str]:
        """The ships a batch commands (no two running batches may share one)."""
        raise NotImplementedError

    def capacity(self, holds: dict[str, int]) -> int:
        """How many units one batch can carry at most, given each ship's cargo capacity."""
        raise NotImplementedError

    def cut(self, units: int) -> None:
        """Lower the cap to `units` (never below what is acquired already): acquire no more than that."""
        raise NotImplementedError


def cut_supply(units: int) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change: lower a running supplier's cap to `units`. No-op on other or finished states."""
    def change(state: BaseState) -> None:
        if isinstance(state, SupplierState) and not state.finished and units < state.units:
            state.cut(max(0, units))
    return change


# --- DirectTradeSupplier ------------------------------------------------------------------------------------------

class TradePhase(StrEnum):
    START = "START"
    DONE_CYCLE = "DONE_CYCLE"


class DirectTradeSupplierState(SupplierState):
    """One ship, one cyclical actor: its task buys the good at `market`, then drops it off. Its other parts are
    whatever whoever builds the supplier gives (`init`, `reset`, `terminate`; None: skipped)."""
    kind: Literal["direct_trade_supply"] = "direct_trade_supply"
    phase: TradePhase = TradePhase.START

    ship: str
    market: str
    max_unit_price: int | None = None
    init: SerializeAsAny[BaseState] | None = None
    reset: SerializeAsAny[BaseState] | None = None
    terminate: SerializeAsAny[BaseState] | None = None

    spent: int = 0
    cycle: SerializeAsAny[CyclicalState] | None = None  # the ship's cyclical actor, once finished

    @field_validator("cycle", "init", "reset", "terminate", mode="before")
    @classmethod
    def _load_cycle(cls, value: Any) -> Any:
        return load_state(value)

    def claims(self) -> set[str]:
        return {ship_lease(self.ship)}

    def done_parts(self) -> list[BaseState]:
        return [self.cycle] if self.cycle is not None else []

    def ships(self) -> list[str]:
        return [self.ship]

    def capacity(self, holds: dict[str, int]) -> int:
        return holds.get(self.ship, 0)

    def cut(self, units: int) -> None:
        self.units = units
        buying = [n for n in for_each_part(self) if isinstance(n, BuyGoodState)]  # running, or not started yet
        for node in buying:
            node.units = min(node.units, units)
        if buying or self.phase is TradePhase.START:
            self.pipeline = min(self.pipeline, units)


async def trade_start(s: DirectTradeSupplierState, ctx: StepContext) -> Outcome:
    parts = {"init": s.init, "reset": s.reset, "terminate": s.terminate}
    if s.prepare is Prepare.TERMINATE:  # no more work: only the ship's terminate part
        s.pipeline = 0
        return Call(CyclicalState(ship=s.ship, prepare=s.prepare, **parts), then=TradePhase.DONE_CYCLE)
    s.pipeline = s.units
    if s.units <= 0:
        return None
    if s.dropoff is None:
        raise SupplyError("no drop-off: the consumer sets one on every batch")
    buy = BuyGoodState(ship=s.ship, good=s.good, at=s.market, units=s.units, max_unit_price=s.max_unit_price)
    drop = s.dropoff.model_copy(deep=True, update={"ship": s.ship, "good": s.good})
    task = SequenceState(ship=s.ship, steps=[buy, drop])
    return Call(CyclicalState(ship=s.ship, prepare=s.prepare, task=task, **parts), then=TradePhase.DONE_CYCLE)


async def trade_done_cycle(s: DirectTradeSupplierState, ctx: StepContext) -> Outcome:
    cycle = s.cycle = finished_sub(s, CyclicalState)
    for node in result_nodes(cycle):
        if isinstance(node, BuyGoodState):
            s.acquired, s.spent, s.left = node.gained, node.spent, node.held
        elif isinstance(node, DropOffState):
            s.dropped += node.dropped
            s.left = node.cargo.get(s.good, 0)
    s.pipeline = 0
    return None


class DirectTradeSupplier(Actor[DirectTradeSupplierState]):
    State = DirectTradeSupplierState
    steps = {
        TradePhase.START: trade_start,
        TradePhase.DONE_CYCLE: trade_done_cycle,
    }
    priority = Priority.INCOME

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return isinstance(error, SupplyError) or is_permanent_error(error)
