"""The state changes MultiShipControl applies to a running pool: adding ships, and taking some out."""
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from actors.jobs import ShipInfo
from actors.multi_ship.checks import _check_fleet, _drop, _lease, _pool
from actors.multi_ship.errors import AllocationError, NotAPool, ShipAlreadyHeld
from actors.multi_ship.state import CyclicalMultiShipState, MultiShipState, PoolPhase
from runtime.leases import ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor


@dataclass
class _AddShips:
    """Lease `ids` for the pool and add them (with their own `inits`, cyclical pools only)."""
    supervisor: Supervisor
    fleet: Mapping[str, ShipInfo]
    ids: list[str]
    inits: Mapping[str, BaseState] | None

    def __call__(self, state: BaseState) -> None:
        s = _pool(state)
        self.check(s)
        _lease(self.supervisor, s, s.tree_claims() | {ship_lease(ship) for ship in self.ids})
        s.ships += self.ids
        s.lent = [ship for ship in s.lent if ship not in self.ids]  # a lent ship given back
        if self.inits:
            s.inits.update({ship: init.model_copy(deep=True) for ship, init in self.inits.items()})

    def check(self, s: MultiShipState) -> None:
        if s.phase is PoolPhase.END:
            raise NotAPool(f"actor {s.actor_id} is ending: every copy has ended")
        if self.inits and not isinstance(s, CyclicalMultiShipState):
            raise AllocationError(f"inits need a cyclical multi-ship actor, not a {s.kind}")
        _check_fleet(self.fleet, self.ids, s.prerequisites)
        held = sorted(set(self.ids) & set(s.ships))
        if held:
            raise ShipAlreadyHeld(f"already in pool {s.actor_id}: {held}")


@dataclass
class _RemoveShips:
    """Take the ships `pick` chooses out of the pool; `removed` and `copies` (their copies to stop) say which."""
    supervisor: Supervisor
    pick: Callable[[MultiShipState], list[str]]
    allow_finish_task: bool
    lend: bool = False  # the ships are lent out: the pool waits for them (`lent`) before it may end
    removed: list[str] = field(default_factory=list)
    copies: list[str] = field(default_factory=list)

    def __call__(self, state: BaseState) -> None:
        s = _pool(state)
        if self.allow_finish_task and not isinstance(s, CyclicalMultiShipState):
            raise AllocationError(f"allow_finish_task needs a cyclical multi-ship actor, not a {s.kind}")
        ships = self.pick(s)
        self.copies[:] = _drop(s, ships, self.allow_finish_task)
        self.removed[:] = ships
        if self.lend:
            s.lent += [ship for ship in ships if ship not in s.lent]
        _lease(self.supervisor, s, s.tree_claims())  # shrinks: never conflicts


@dataclass
class _Unlend:
    """Stop waiting for lent ships that will not come back (`lent`); the pool may then end."""
    ships: list[str]

    def __call__(self, state: BaseState) -> None:
        s = _pool(state)
        s.lent = [ship for ship in s.lent if ship not in self.ships]
