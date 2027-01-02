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
end). DeliverContract (actors/deliver.py) delivers to a contract, SupplyConstruction (actors/construction/) to a
construction site; storage drop-offs and sales can follow.

**Acquisition** (`AcquireState`): "get `units` more of `good` into this ship's hold at `at`". It reports `held`
(units of the good aboard) and `gained` (units it added). `units` may be lowered while it runs (`cut_supply`).
- `BuyGood` (`BuyGoodState`, kind `acquire_buy`): buy at the market at `at`; with a price limit, re-read the market
  before every lot: above `max_unit_price` stop (DONE) with what it has, or fail if it bought none; above
  `stop_above` stop (DONE) even with nothing; `paced`: re-read and take turns, never stop on price.
  Short of credits it waits; a gate buyer (GATE budget tag) with some of the good aboard stops (DONE) instead.
- `MineGood` (`MineGoodState`, kind `acquire_mine`, actors/mining.py): extract at the asteroid at `at`.

**Every actor a supplier runs for a ship is a cyclical actor** (`CyclicalState`, actors/cyclical.py): one cycle per
batch, its task ending with the drop-off (Y) where the ship carries the good to the end of the line. The consumer
sets the supplier's `prepare` flag, which the supplier passes on: INIT on a supplier's first batch, RESET on the
next ones, and TERMINATE once no more is needed (a batch that only runs each ship's `terminate` part: no
acquisition, no drop-off). What the parts are is up to whoever builds the supplier (actors/contract_plan.py).

**DirectTradeSupplier** (`DirectTradeSupplierState`, kind `direct_trade_supply`): one ship, one cyclical actor whose
task is a `SequenceState` of buying the good at `market` (`BuyGoodState`) and the drop-off; its `init`, `reset` and
`terminate` parts are the supplier's own fields. Its `pace_above` is a soft limit (`soft_limit()`): no units are held
back for it, and its BuyGood is only `paced` (turns, a price read per lot) and never stops on price. MultiStepSupplier
(actors/multi_step.py) chains ships.

Crash safety: an acquisition fixes `start_held` at its first read of the ship, and every decision compares the cargo
as last read with `start_held + units`, never a counter; reconcile re-reads the ship after a failed or lost request,
so a purchase applied unseen shows as cargo and is not repeated.
"""
from actors.supply.acquire import WAKE, AcquireState, DropOffState, SupplyError, free_room, see_cargo, see_ship
from actors.supply.buy import BuyGood
from actors.supply.buy_state import BuyGoodState, BuyPhase, trade_lease
from actors.supply.credits import CREDITS_WAIT
from actors.supply.direct import DirectTradeSupplier, DirectTradeSupplierState
from actors.supply.impact import DEFAULT_STEP, IMPACT_MEMORY, observed_step, price_now, units_under
from actors.supply.supplier import SupplierState, cut_supply

__all__ = [
    "AcquireState", "BuyGood", "BuyGoodState", "BuyPhase", "CREDITS_WAIT", "DirectTradeSupplier",
    "DirectTradeSupplierState",
    "DropOffState", "SupplierState", "SupplyError", "WAKE", "cut_supply", "free_room", "see_cargo", "see_ship",
    "trade_lease", "DEFAULT_STEP", "IMPACT_MEMORY", "observed_step", "price_now", "units_under",
]
