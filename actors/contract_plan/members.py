"""A contract plan's members protocol (runtime/state/protocol.py).

Roles: `command` (the plan's own ship, fixed) and `buyer` (live): a buyer joins before the suppliers are built (the
plan builds one supplier per buyer) and while the haul runs (one supplier per bought good is added to the running
FulfillContract, which sends it batches from its next round). A buyer leaves only before the haul starts. `miner` and
`hauler` are fixed once the plan runs: a mining supplier's crew is built once, as one MultiStepSupplier."""
from typing import Any

from actors.contract import ContractState
from actors.multi_ship.prerequisites import ShipPrerequisites
from actors.supply import DirectTradeSupplierState
from runtime.parts import with_ship
from runtime.state import Member, Removal, RoleSpec
from runtime.state.members import AllocationError, NotAPool, RoleNotLive

_BUYER = ShipPrerequisites(min_cargo_capacity=1)  # a buyer carries what it buys


class ContractMembers:
    """Mixed into ContractPlanState."""

    def members(self) -> list[Member]:
        roles = [("buyer", self.buyers), ("miner", self.miners), ("hauler", self.haulers)]
        return [Member(ship=self.ship, role="command")] + [Member(ship=x, role=r, lent=x in self.borrowed)
                                                           for r, ships in roles for x in ships]

    def roles(self) -> dict[str, RoleSpec]:
        return {"command": RoleSpec(live=False, min=1, max=1), "buyer": RoleSpec(prerequisites=_BUYER),
                "miner": RoleSpec(live=False), "hauler": RoleSpec(live=False)}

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
            haul.suppliers = [*haul.suppliers, *(with_ship(t, ship) for t in templates)]

    def remove_members(self, role=None, ships=None, count=None, *, finish_task=False, **kw: Any) -> Removal:
        picked = self.pick_members(role, ships, count)
        if isinstance(self.sub, ContractState) or self.phase.value == "HAULED":
            raise RoleNotLive(f"buyers cannot leave contract plan {self.actor_id} once its haul has started")
        fixed = sorted(set(picked) - set(self.buyers) | set(picked) & set(self.borrowed))
        if fixed:
            raise RoleNotLive(f"only the plan's own buyers can leave, not {fixed} (miners, haulers, borrowed ships)")
        self.buyers = [ship for ship in self.buyers if ship not in picked]
        return Removal(removed=picked)
