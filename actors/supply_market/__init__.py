"""
SupplyMarket: supply a market with a good, the `supply_market` operation. It is the contract operation with a
different drop-off: PlanContract's sourcing, buyers, borrowing and diversion, and FulfillContract's batches, but what
ends the line is a sale at the target market (SellAtMarket, actors/market_drop) instead of a delivery to a contract.

`SupplyPlanState(ship, market, good, units, source="auto", max_unit_price=None, max_loss_per_unit=0,
max_total_loss=None, buyers=[], borrow, burn, time_value)` is a ContractPlanState whose one "delivery term" is its
own order (`market`, `good`, `units`): nothing is read, negotiated or accepted, so its phases are PlanContract's from
the ship to the haul (SHIP, WAYPOINTS, MARKETS, BORROW, DIVERT, HAULED; the contract phases never run). `source`:
`auto` (the sourcing rule, actors/contract_plan/sourcing.py: running extraction operations carry part of it when
that costs less than buying), `buy` (extraction `never`), `extract` (extraction `only`: nothing is bought, running
extraction operations of the system must yield the good, else the plan fails; their diversion sells at the market:
actors/extraction/diversion.py). The ship, its buyers and the market are in one system; extraction operations of
other systems are not used.
Buyers are not claims of the budget (a trade-like spender), the loss cap bounds them.

`SupplyHaulState` (kind `supply_haul`) is a ContractState (FulfillContract's haul) with hooks overridden
(actors/contract/hooks.py): it reads nothing, it counts what it sold (its finished batches' `dropped`, plus what the
operations sold for it) and wants `units` of it; its batches' drop-off sells at the market; no fulfilling. A rule per
round, from the cache:
- the **buy limit**: the market's last known price per unit + `max_loss_per_unit` - the fuel per unit of a trip seller
  -> market (margin.py), floored (loss.py). Every buyer batch is sized under it (BuyingRoom) and its BuyGood stops above
  it (`stop_above`, the price re-read every lot); with the price not known there is no limit until a sale shows it.
  When nothing runs and units wait on it, or two batches in a row buy nothing under it, the haul stops (nothing more
  is bought, what is aboard is sold) and the plan ends DONE with a `reason`.
- `max_total_loss`: the top-level actor's ledger net, less the cost of units bought and not yet sold, as a loss; above
  it the haul stops the same way.
`wind_down` (live) stops the buying the same way: what is aboard is sold and the plan ends DONE.
`max_unit_price`, `max_loss_per_unit` and `max_total_loss` are live (`PATCH /operations/{id}`): the haul reads them from
its plan every round. The operation ends DONE when `units` are sold; `sold`, `reason`, `earned` and `lots` (every sale:
units, price per unit, when: the market's price as our selling moves it, `sale_lots()` while the haul runs) are on the
plan. The units extraction operations sell for it are counted from their diversion (`diverted_delivered`), the most
seen each round: a claim that lapses between rounds loses its last units from the count.
"""
from actors.supply_market.actor import FulfillSupply, PlanSupply, supply_market_job
from actors.supply_market.haul import SupplyHaulState
from actors.supply_market.state import SupplyPlanState

__all__ = ["FulfillSupply", "PlanSupply", "SupplyHaulState", "SupplyPlanState", "supply_market_job"]
