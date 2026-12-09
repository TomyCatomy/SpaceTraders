"""
PlanContract: take on a PROCUREMENT contract end to end. Pick (or negotiate) the contract, work out where each good
comes from, accept it, then hand it to FulfillContract (actors/contract.py) with one supplier per source.

`ContractPlanState(ship, contract_id=None, negotiate=True, max_unit_price=None, price_max_age=1h, buyers=[],
miners=[], haulers=[], prefer_mining=False, burn=True, time_value=CONTRACT_TIME_VALUE)`. `burn` and `time_value`
are the contract's travel settings, passed to every trip of its ships (suppliers' init/reset, BuyGood, MineGood, the
stand-bys, DeliverContract, SellCargo): with `burn` they may fly BURN hops (`TravelState.allow_burn`), where the time
saved at `time_value` credits/s (default 20/s, 72k/h, a documented constant rather than an estimate from the contract;
None: by time, the fastest route) is worth the fuel; contracts are time-bound and fuel is a small part of their cost:
1. **Contract:** read the ship (position), then the given contract, or the agent's contracts: the first usable one
   (unfulfilled PROCUREMENT before its deadlines, accepted ones first). With none, dock if needed and negotiate one at
   the ship's waypoint (unless `negotiate=False`).
2. **Sources, before accepting:** read the system's waypoints and every marketplace (STATIC_MAX_AGE, one per step).
   A market sells a good it lists as an export or exchange. Each good still needed gets:
   - a seller (`choose_seller`): the cheapest market with a known recent price (from the reads and the cache's
     `CacheReader.cheapest`, at most `price_max_age` old), else the shortest trip ship -> market -> destination,
     exports first. The ship and every ship in `buyers` buy it there: one `DirectTradeSupplier` each, paced by the
     contract's payment per unit (`unit_limits`, limits.py; no limit without known prices): a soft limit that sizes
     batches but never stops a buyer, so an accepted contract never stalls on price (`max_unit_price` replaces it
     as the one, hard, limit);
   - or, if no market sells it (or `prefer_mining`) and `miners` are given, an asteroid (`choose_mine`): the best
     valid cached survey yield (`CacheReader.waypoint_yield`), else the nearest asteroid whose deposit traits suggest
     the good, not stripped first. One `MultiStepSupplier`: the miners extract it (`MineGood`), and the `haulers`, if
     any, take it over at the asteroid and deliver it (else the miners deliver it themselves).
   A good with no source fails the plan *without accepting* (ContractError).
3. **Profit check** (margin.py): `expected_margin`, the payment less the goods at the known prices and rough CRUISE
   fuel, kept on the state; a contract expected to lose is still accepted (`accepted_at_loss`): the game cannot
   decline an offer, nor negotiate another while one is unfulfilled, and the plan never waits for a better one.
4. **Accept** (if not yet), then `Call(ContractState(...))` with the suppliers. The plan is DONE when the contract is
   fulfilled; a failed FulfillContract fails it.

Every decision comes from `_next` and the contract as last read. Reconcile after a mutating phase (dock, negotiate,
accept) goes back to SHIP, which re-reads the ship and the contract (or the list, which shows a negotiated contract
whose response was lost), so neither is repeated. The sources and the chosen sellers are kept on the state, so a
resumed plan buys where the first run would have.

The planner claims every ship it names and, once known, the contract. Failures as infeasible (ContractError) are
remembered for INFEASIBLE_COOLDOWN, so the `contract` and `mine_contract` jobs decline meanwhile.
"""
from actors.contract_plan.actor import PlanContract, contract_job, mine_contract_job
from actors.contract_plan.state import CONTRACT_TIME_VALUE, ContractPlanState
from actors.contract_plan.suppliers import build_suppliers

__all__ = [
    "CONTRACT_TIME_VALUE", "ContractPlanState", "PlanContract", "build_suppliers", "contract_job", "mine_contract_job",
]
