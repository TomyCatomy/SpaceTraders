"""Sizing supplier batches to what is still needed, cutting them, and winding them down."""
from uuid import uuid4

from actors.contract.impact import BuyingRoom, share
from actors.contract.state import ContractError, ContractPhase, ContractState
from actors.cyclical import Prepare
from actors.deliver import DeliverContractState
from actors.supply import WAKE, SupplierState, cut_supply
from runtime.actor import Outcome, Spawn, StepContext
from runtime.parts import apply_to_parts
from runtime.state import BaseState


def _batch(s: ContractState, index: int, units: int) -> SupplierState:
    """A copy of supplier `index` for `units`. Its buyer keeps the supplier's `credit_floor` (waits for credits
    rather than spend below it), except a batch that covers everything still uncovered (`completes`: the floor is
    lifted when the credits pay for all of it)."""
    template = s.suppliers[index]
    holds = {ship: s.holds.get(ship, 0) for ship in template.ships()}
    dropoff = DeliverContractState(contract_id=s.contract_id, good=template.good, burn=s.burn,
                                   time_value=s.time_value)
    prepare = Prepare.RESET if index in s.started else Prepare.INIT  # a supplier's first batch initializes
    if index not in s.started:
        s.started.append(index)
    update = {"actor_id": uuid4().hex, "units": units, "pipeline": units, "holds": holds, "dropoff": dropoff,
              "prepare": prepare}
    completes = units >= sum(s.remaining.values()) - sum(s.sampled.values())  # nothing more is needed after it
    if completes and hasattr(template, "completes"):
        update["completes"] = True
    return template.model_copy(deep=True, update=update)


def _plan(s: ContractState, ctx: StepContext) -> tuple[list[tuple[int, SupplierState]], dict[str, int]]:
    """New batches (supplier index, batch) for the uncovered units of each good, and the excess per good where more
    is flowing than still needed. Limited buyers are capped by what their market sells under the limit (impact.py)."""
    new: list[tuple[int, SupplierState]] = []
    excess: dict[str, int] = {}
    room, s.waiting = BuyingRoom(s, ctx), {}
    busy = {ship for info in s.batches.values() for ship in s.suppliers[info.supplier].ships()}
    for good, remaining in s.remaining.items():
        uncovered = remaining - s.sampled.get(good, 0)
        if uncovered < 0:
            excess[good] = -uncovered
        elif uncovered > 0:
            new += _new_batches(s, good, uncovered, busy, room)
    return new, excess


def _new_batches(s: ContractState, good: str, uncovered: int, busy: set[str],
                 room: BuyingRoom) -> list[tuple[int, SupplierState]]:
    """Batches of the idle suppliers of `good` sharing `uncovered`, each within its capacity and the room under its
    price limit; marks their ships busy."""
    idle = _idle_suppliers(s, good, busy)
    each, new = share(s, idle, uncovered, room), []
    for i in idle:
        capacity = s.suppliers[i].capacity(s.holds)
        units = room.cap(s.suppliers[i], min(each, uncovered, capacity if capacity > 0 else each))
        if units > 0:
            new.append((i, _batch(s, i, units)))
            busy.update(s.suppliers[i].ships())
            uncovered -= units
    return new


def _idle_suppliers(s: ContractState, good: str, busy: set[str]) -> list[int]:
    """Suppliers of `good` that can start now, no two sharing a ship; lately failed ones last."""
    candidates = [i for i, supplier in enumerate(s.suppliers)
                  if supplier.good == good and i not in s.given_up and not s.out(i)]
    if not candidates and not any(info.good == good for info in s.batches.values()):
        why = f" (given up: {'; '.join(s.problems[-3:])})" if s.problems else ""
        raise ContractError(f"no supplier left for {good}{why}")
    idle: list[int] = []
    for i in sorted(candidates, key=lambda i: s.batch_failures.get(i, 0)):
        ships = set(s.suppliers[i].ships())
        if not ships & busy and not any(ships & set(s.suppliers[j].ships()) for j in idle):
            idle.append(i)
    return idle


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
    for index in [i for i in s.started if not s.out(i)]:
        template = s.suppliers[index]
        if not ships & set(template.ships()):
            ships |= set(template.ships())
            batches.append(template.model_copy(deep=True, update={"actor_id": uuid4().hex, "units": 0,
                                                                  "pipeline": 0, "prepare": Prepare.TERMINATE}))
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
