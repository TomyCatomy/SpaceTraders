"""A pool's members protocol (runtime/state/protocol.py): its ships are one role, each running a template copy."""
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar

from actors.multi_ship.errors import AllocationError, NotAPool, NotEnoughShips, ShipAlreadyHeld, ShipNotHeld
from runtime.actor import actor_for
from runtime.state import BaseState, Member, Removal, RoleSpec
from runtime.state.protocol import check_fleet

if TYPE_CHECKING:
    from actors.multi_ship.state import MultiShipState


def _ids(ships) -> list[str]:
    ids = [ships] if isinstance(ships, str) else list(ships)
    duplicates = sorted({ship for ship in ids if ids.count(ship) > 1})
    if duplicates:
        raise AllocationError(f"ships given more than once: {duplicates}")
    return ids


def _check_inits(ids: list[str], inits: Mapping[str, BaseState] | None) -> None:
    """Per-ship init actors must be for ships of the same call and be actor states."""
    for ship, init in (inits or {}).items():
        if ship not in ids:
            raise AllocationError(f"an init for {ship}, which is not among the ships {ids}")
        if not isinstance(init, BaseState):
            raise AllocationError(f"the init for {ship} is not an actor state")
        _check_actor(init)


def _check_actor(state: BaseState) -> None:
    try:
        actor_for(state)
    except LookupError as error:
        raise AllocationError(str(error)) from error


def _drop(s: "MultiShipState", ships: list[str], allow_finish_task: bool) -> list[str]:
    """Take `ships` out of the pool's state; returns the ids of their running copies (to release)."""
    copies = []
    for ship in ships:
        s.ships.remove(ship)
        s.forget(ship)
        copy = s.running.pop(ship, None)
        if copy is not None:
            s.dropped[copy] = allow_finish_task
            copies.append(copy)
    return copies


def removal_order(s: "MultiShipState") -> list[str]:
    """Which ships a removal by count takes first: idle ones (their copy has ended), then the others, most recently
    added first within each group."""
    newest_first, idle = list(reversed(s.ships)), set(s.idle())
    return [ship for ship in newest_first if ship in idle] + [ship for ship in newest_first if ship not in idle]


class PoolMembers:
    """Mixed into MultiShipState: the one role of the template's kind (`member_role`), live, with the pool's
    prerequisites. Joining ships may bring their own `inits` (cyclical pools); `lend` leaves ships out as lent."""
    cyclical: ClassVar[bool] = False

    def member_label(self) -> str:
        return "pool"

    def members(self) -> list[Member]:
        role = self.template.member_role
        return [Member(ship=s, role=role) for s in self.ships] + [Member(ship=s, role=role, lent=True)
                                                                  for s in self.lent]

    def roles(self) -> dict[str, RoleSpec]:
        return {self.template.member_role: RoleSpec(min=1, prerequisites=self.prerequisites)}

    def check_add_members(self, role, ships, *, site=None, fleet=None, inits=None, **kw: Any) -> None:
        if site is not None or role not in (None, self.template.member_role):
            raise AllocationError(f"pool {self.actor_id} takes ships without a role or site")
        ids = list(ships)
        if self.phase == "END":
            raise NotAPool(f"actor {self.actor_id} is ending: every copy has ended")
        if inits and not self.cyclical:
            raise AllocationError(f"inits need a cyclical multi-ship actor, not a {self.kind}")
        _check_inits(ids, inits)
        if fleet is not None and ids:
            check_fleet(fleet, ids, self.roles()[self.template.member_role])
        held = sorted(set(ids) & set(self.ships))
        if held:
            raise ShipAlreadyHeld(f"already in pool {self.actor_id}: {held}")

    def add_members(self, role, ships, *, site=None, fleet=None, inits=None, **kw: Any) -> None:
        self.check_add_members(role, ships, site=site, fleet=fleet, inits=inits)
        self.ships += list(ships)
        self.lent = [ship for ship in self.lent if ship not in ships]  # a lent ship given back
        if inits:
            self.inits.update({ship: init.model_copy(deep=True) for ship, init in inits.items()})

    def pick_members(self, role=None, ships=None, count=None) -> list[str]:
        if ships is None:
            if isinstance(count, bool) or not isinstance(count, int) or count < 0:
                raise AllocationError(f"count must be a non-negative integer, not {count!r}")
            if count > len(self.ships):
                raise NotEnoughShips(f"pool {self.actor_id} holds {len(self.ships)} ship(s), cannot remove {count}")
            return removal_order(self)[:count]
        missing = sorted(set(ships) - set(self.ships))
        if missing:
            raise ShipNotHeld(f"not in pool {self.actor_id}: {missing}")
        return list(ships)

    def remove_members(self, role=None, ships=None, count=None, *, finish_task=False, lend=False,
                       **kw: Any) -> Removal:
        if finish_task and not (self.cyclical or self.template.finishes_tasks):
            raise AllocationError(f"allow_finish_task needs a cyclical multi-ship actor, not a {self.kind}")
        picked = self.pick_members(role, ships, count)
        copies = _drop(self, picked, finish_task)
        if lend:
            self.lent += [ship for ship in picked if ship not in self.lent]
        return Removal(removed=picked, copies=copies)
