"""
BuildGate: finish a construction site (our system's jump gate) by buying each missing material at the cheapest known
seller and supplying it, in rounds, within a credit budget, with its own ships and ships borrowed from pools.

`BuildGateState(ship=None, system=None, gate=None, buyers=[], credit_reserve=100_000, max_unit_price=None,
price_max_age=1h, borrow=3, burn=True, time_value=CONTRACT_TIME_VALUE)`; started by the `gate` job (with the offered
ship) or directly (`POST /actors`, no ship: it then works with borrowed ships only). It claims its ships and
`construction:<gate>`, so one BuildGate runs per site.

1. **Setup:** the system's waypoints (the gate: the JUMP_GATE unless given), every market (STATIC_MAX_AGE: who
   exports or exchanges what), the hold of every ship (cached up to STATIC_MAX_AGE; a borrowed ship's when it joins).
2. **Rounds** (the consumer, like FulfillContract): take the running batches' pipelines, read the site fresh
   (`FetchConstruction`; each read and each supply response also goes into the cache for HQ). Per material
   `uncovered = required - fulfilled - pipelines`. Excess is cut off running batches (`cut_supply`; all of it once
   the site is complete). With some uncovered, read the credits fresh; the budget is credits - `credit_reserve` -
   what the running batches may still spend (pipeline x unit price, erring high). Per material, the seller is the
   cheapest price the cache knows within `price_max_age` (rule `fresh`), else the cheapest older one of any age (rule
   `stale`: bought anyway, its stop price from the old price x margin; BuyGood re-reads the market before every lot,
   so the first trip refreshes it and nothing deadlocks on a gate without ships), else the market selling it nearest
   the gate (rule `nearest`: bought only under a `max_unit_price`); `price_rules` records the rule per good;
   the **unit price** a batch may pay is `max_unit_price` (capped at the known
   price x PRICE_MARGIN), or the known price x PRICE_MARGIN (1.25) without a limit. A known price above the limit,
   no known price and no limit, or no seller: none is bought this round (`waiting` says why). Each idle ship gets a
   batch of at most its hold and what the budget buys at the unit price: a DirectTradeSupplier (init / reset: the trip
   to the market; terminate: SellCargo) whose BuyGood re-reads the market before every lot and stops at
   `stop_above` = the unit price (so a scarce good whose price climbs as we buy, in small trade volumes, is bought
   only while it is cheap enough, and never beyond the budget), and whose drop-off is SupplyConstruction
   (actors/construction/). Plan again when a batch finishes, a lent ship arrives, or after `poll`.
3. **Borrowing:** when material is uncovered and affordable but no idle ship is left, it asks (`ship_request`) for up
   to `borrow` ships (one per hold still needed); the Dispatcher lends idle or `lendable()` pool ships (trade
   shuttles with empty holds) and takes them back when BuildGate ends. **Handing back** (returns.py): once nothing is
   bought, runs or is worth borrowing for during `return_after` (10 min: paused at a `max_unit_price` of 0, prices
   above the limits, no credits), the borrowed ships without gate material aboard leave the gate build (`returned`)
   and the Dispatcher gives them back; they are asked for again as soon as material is affordable. A change of the
   live params ends the wait, so the next plan uses them at once.
4. **End:** the site complete and no batch running: one TERMINATE batch per ship that ran (sells what is left aboard),
   then DONE. A ship whose batches failed `max_failures` times in a row is left out; with no ship left and nothing
   more to borrow it fails (BuildGateError).

Purchases go into the ledger through BuyGood's write-back, counted for BuildGate (it holds the ships' leases).

Crash safety: every round decides from the site and credits as read and the batches' own reports, never from counts
of what it did; batches are saved with BuildGate when spawned and keep their own crash safety (BuyGood, the
drop-off). A batch finishing between taking the pipelines and the read makes it read again.
"""
from actors.build_gate.actor import BuildGate
from actors.build_gate.job import gate_job
from actors.build_gate.plan import choose_seller, plan_batches, unit_budget
from actors.build_gate.state import (
    DEFAULT_CREDIT_RESERVE,
    PRICE_MARGIN,
    BuildGateError,
    BuildGateState,
    GateBatch,
    GatePhase,
)

__all__ = [
    "BuildGate", "BuildGateError", "BuildGateState", "DEFAULT_CREDIT_RESERVE", "GateBatch", "GatePhase",
    "PRICE_MARGIN", "choose_seller", "gate_job", "plan_batches", "unit_budget",
]
