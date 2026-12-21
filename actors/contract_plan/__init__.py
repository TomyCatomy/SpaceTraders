"""
PlanContract: take on a PROCUREMENT contract end to end. Pick (or negotiate) the contract, work out where each good
comes from, accept it, then hand it to FulfillContract (actors/contract.py) with one supplier per source.

`ContractPlanState(ship, contract_id=None, negotiate=True, max_unit_price=None, price_max_age=1h, buyers=[],
extraction="auto", burn=True, time_value=CONTRACT_TIME_VALUE)`. `burn` and `time_value` are the contract's travel
settings, passed to every trip of its ships (suppliers' init/reset, BuyGood, the stand-bys, DeliverContract,
SellCargo): with `burn` they may fly BURN hops (`TravelState.allow_burn`), where the time saved at `time_value`
credits/s (default 20/s, 72k/h, a documented constant rather than an estimate from the contract; None: by time, the
fastest route) is worth the fuel; contracts are time-bound and fuel is a small part of their cost:
1. **Contract:** read the ship (position, speed), then the given contract, or the agent's contracts: the first usable
   one (unfulfilled PROCUREMENT before its deadlines, accepted ones first). With none, dock if needed and negotiate
   one at the ship's waypoint (unless `negotiate=False`).
2. **Sources, before accepting:** read the system's waypoints and every marketplace (STATIC_MAX_AGE, one per step).
   A market sells a good it lists as an export or exchange. Each good still needed gets a seller
   (`choose_seller`): the cheapest market with a known recent price (from the reads and the cache's
   `CacheReader.cheapest`, at most `price_max_age` old), else the shortest trip ship -> market -> destination,
   exports first. The ship and every ship in `buyers` buy it there: one `DirectTradeSupplier` each, paced by the
   contract's payment per unit (`unit_limits`, limits.py): a soft limit that sizes batches but never stops a buyer,
   so an accepted contract never stalls on price (`max_unit_price` replaces it as the one, hard, limit). A good no
   market sells needs a running extraction operation that yields it; with none the plan fails *without accepting*
   (ContractError).
3. **Sourcing** (`extraction`, sourcing.py, candidates.py, divert.py): per good, once, a pure rule (documented in
   sourcing.py) decides whether running extraction operations carry part or all of it to the contract instead of or
   besides buying: an operation is used only if its opportunity cost (its normal profit over the time it would be
   diverted) is less than buying the same units would cost, and extraction supplies at most what it can yield in
   twice the buy-only time; the rest is bought. `never` buys only. The decision is `ContractPlanState.sourcing`
   (per good the choices with units, seconds and opportunity cost, the units to buy, the numbers, the reason).
4. **Profit check** (margin.py): `expected_margin`, the payment less the goods at the known prices and rough CRUISE
   fuel, kept on the state; a contract expected to lose is still accepted (`accepted_at_loss`): the game cannot
   decline an offer, nor negotiate another while one is unfulfilled, and the plan never waits for a better one.
5. **Accept** (if not yet). **Divert:** with operations chosen, the plan waits in DIVERT (at most DIVERT_WAIT) while
   the dispatcher puts `diversion_request()` to them (`claim_diversion`, like loans: `ship_request` / `offer_ships`);
   the operation then carries the good (actors/extraction/diversion.py) and FulfillContract counts what the
   operations that took their share still owe as pipeline (`ContractState.diverted`), so it does not over-buy. A claim
   lapses at the end of its window, when the plan ends, or when the plan releases it after the haul.
6. `Call(ContractState(...))` with the suppliers. The plan is DONE when the contract is fulfilled; a failed
   FulfillContract fails it.

Every decision comes from `_next` and the contract as last read. Reconcile after a mutating phase (dock, negotiate,
accept) goes back to SHIP, which re-reads the ship and the contract (or the list, which shows a negotiated contract
whose response was lost), so neither is repeated. The sources, the sourcing decision and the chosen sellers are kept
on the state, so a resumed plan buys where the first run would have, and asks the same operations (claims are
idempotent).

The planner claims every ship it names and, once known, the contract. Failures as infeasible (ContractError) are
remembered for INFEASIBLE_COOLDOWN, so the `contract` job declines meanwhile. Buyers may join and leave while it
runs (members.py).
"""
from actors.contract_plan.actor import PlanContract, contract_job
from actors.contract_plan.state import CONTRACT_TIME_VALUE, ContractPlanState
from actors.contract_plan.suppliers import build_suppliers

__all__ = ["CONTRACT_TIME_VALUE", "ContractPlanState", "PlanContract", "build_suppliers", "contract_job"]
