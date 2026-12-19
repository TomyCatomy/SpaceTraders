"""A contract plan's members protocol (runtime/state/protocol.py).

Roles: `command` (the plan's own ship, fixed) and `buyer` (live). A buyer joins before the suppliers are built (the
plan builds one supplier per buyer) and while the haul runs (one supplier per bought good is added to the running
FulfillContract, which sends it batches from its next round). A buyer leaves before the haul starts at once; during
the haul it is `leaving` (ContractState.leaving): its supplier finishes the batch it is on (what it carries is
delivered, nothing is stranded), starts no new one, and once the batch is taken over the ship is `gone`, its lease
released; an idle buyer is gone at once. A ship lent by a pool (`borrowed`) leaves the same way
through `release_borrowed` (the borrower's remove); the dispatcher then returns it to its lender."""
from typing import Any

from actors.contract import ContractState
from actors.multi_ship.prerequisites import ShipPrerequisites
from actors.supply import DirectTradeSupplierState
from runtime.parts import with_ship
from runtime.state import Member, Removal, RoleSpec
from runtime.state.borrow import cut_field
from runtime.state.members import AllocationError, NotAPool, RoleNotLive, ShipNotHeld

_BUYER = ShipPrerequisites(min_cargo_capacity=1)  # a buyer carries what it buys


class ContractMembers:
    """Mixed into ContractPlanState."""

    def members(self) -> list[Member]:
        haul = self._haul()
        leaving = [] if haul is None else [x for x in haul.leaving if x not in self.buyers]
        buyers = [Member(ship=x, role="buyer", lent=x in self.borrowed) for x in [*self.buyers, *leaving]]
        return [Member(ship=self.ship, role="command"), *buyers]

    def roles(self) -> dict[str, RoleSpec]:
        return {"command": RoleSpec(live=False, min=1, max=1), "buyer": RoleSpec(prerequisites=_BUYER)}

    def _haul(self) -> ContractState | None:
        return self.sub if isinstance(self.sub, ContractState) and not self.sub.finished else None

    def check_add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        if self.finished or self.fulfilled or (isinstance(self.sub, ContractState) and self.sub.finished):
            raise NotAPool(f"contract plan {self.actor_id} has ended or is done hauling")
        super().check_add_members(role, ships, site=site, **kw)
        taken = sorted(set(ships) & set(self.offered))
        if taken:
            raise AllocationError(f"already offered to contract plan {self.actor_id}: {taken}")

    def add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        self.check_add_members(role, ships, site=site, **kw)
        self.buyers = [*self.buyers, *ships]
        haul = self._haul()
        if haul is not None:
            self._join_haul(haul, ships, kw.get("fleet") or {})

    def _join_haul(self, haul: ContractState, ships: list[str], fleet) -> None:
        """One more supplier per bought good for each new buyer; its hold size is known from the fleet."""
        templates = [s for s in haul.suppliers if isinstance(s, DirectTradeSupplierState) and s.ship == self.ship]
        for ship in ships:
            haul.holds[ship] = fleet[ship].cargo_capacity
            if ship in haul.gone or ship in haul.leaving:  # back again: its suppliers are still there
                haul.gone = [x for x in haul.gone if x != ship]
                haul.leaving = [x for x in haul.leaving if x != ship]
                continue
            haul.suppliers = [*haul.suppliers, *(with_ship(t, ship) for t in templates)]

    def remove_members(self, role=None, ships=None, count=None, *, finish_task=False, **kw: Any) -> Removal:
        picked = self.pick_members(role, ships, count)
        fixed = sorted(set(picked) - set(self.buyers) | set(picked) & set(self.borrowed))
        if fixed:
            raise RoleNotLive(f"only the plan's own buyers can leave, not {fixed} (the command ship, borrowed ships)")
        return self._leave_plan(picked)

    def cut_borrow(self, ships):
        return cut_field(self, ships)

    def release_borrowed(self, ships, **kw: Any) -> Removal:
        missing = sorted(set(ships) - set(self.borrowed) - set(self.offered))
        if missing:
            raise ShipNotHeld(f"not borrowed by contract plan {self.actor_id}: {missing}")
        self.offered = [x for x in self.offered if x not in ships]
        mine = [x for x in ships if x in self.borrowed]
        self.borrowed = [x for x in self.borrowed if x not in mine]
        return self._leave_plan(mine)

    def _leave_plan(self, picked: list[str]) -> Removal:
        self.buyers = [ship for ship in self.buyers if ship not in picked]
        haul = self._haul()
        if haul is None:
            return Removal(removed=picked)
        finishing = _leave(haul, picked)
        return Removal(removed=picked, finishing=finishing)


def _leave(haul: ContractState, ships: list[str]) -> list[str]:
    """Buyers out of the running haul: the ones in a batch finish it first (returned); the others are gone."""
    busy = {ship for info in haul.batches.values() for ship in haul.suppliers[info.supplier].ships()}
    finishing = [ship for ship in ships if ship in busy]
    haul.leaving = [*haul.leaving, *finishing]
    haul.gone = [*haul.gone, *(ship for ship in ships if ship not in busy)]
    return finishing
