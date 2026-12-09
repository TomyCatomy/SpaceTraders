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
   stops flowing at once (what is aboard still goes on). Limited buyers (`SupplierState.price_limit`) get per market
   only what it sells under their limit, less what running batches there will still buy (impact.py); the rest waits
   (`waiting`), planned again every `poll`, and never fails the contract. A soft limit (`soft_limit`, the contract
   plan's default) never waits with nothing on its way: one batch per market goes whole whatever the price.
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
from actors.contract.actor import FulfillContract
from actors.contract.batches import stop_contract
from actors.contract.state import (
    INFEASIBLE_COOLDOWN,
    Batch,
    ContractError,
    ContractState,
    recently_infeasible,
    remember_infeasible,
)

__all__ = [
    "Batch", "ContractError", "ContractState", "FulfillContract", "INFEASIBLE_COOLDOWN", "recently_infeasible",
    "remember_infeasible", "stop_contract",
]
