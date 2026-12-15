"""A gate build's members protocol (runtime/state/protocol.py): every ship is a `buyer`, live.

A joining ship has its hold read in the next planning step and buys from the round after. A leaving ship that is
buying right now finishes its batch first (`leaving`: no new batch for it; it goes when the batch is taken over), so
it is `finishing`. Ships lent by a pool (`borrowed`) go back with the loan, not through here."""
from typing import Any

from actors.multi_ship.prerequisites import ShipPrerequisites
from runtime.state import Member, Removal, RoleSpec
from runtime.state.members import NotAPool, RoleNotLive, ShipAlreadyHeld

_BUYER = ShipPrerequisites(min_cargo_capacity=1)


class GateMembers:
    """Mixed into BuildGateState."""

    def members(self) -> list[Member]:
        return [Member(ship=x, role="buyer", lent=x in self.borrowed) for x in self.all_ships()]

    def roles(self) -> dict[str, RoleSpec]:
        return {"buyer": RoleSpec(min=1, prerequisites=_BUYER)}

    def check_add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        if self.finished or self.complete:
            raise NotAPool(f"gate build {self.actor_id} has ended or the gate is complete")
        super().check_add_members(role, ships, site=site, **kw)
        offered = sorted(set(ships) & set(self.offered))
        if offered:
            raise ShipAlreadyHeld(f"already offered to gate build {self.actor_id}: {offered}")

    def add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        self.check_add_members(role, ships, site=site, **kw)
        self.buyers = [*self.buyers, *ships]

    def remove_members(self, role=None, ships=None, count=None, *, finish_task=False, **kw: Any) -> Removal:
        picked = self.pick_members(role, ships, count)
        lent = sorted(set(picked) & set(self.borrowed))
        if lent:
            raise RoleNotLive(f"{lent} are on loan from a pool; they go back when the gate build ends")
        busy = {batch.ship for batch in self.batches.values()}
        for ship in picked:
            if ship in busy:
                self.leaving = [*self.leaving, ship]
            else:
                self.forget_ship(ship)
        return Removal(removed=picked, finishing=[ship for ship in picked if ship in busy])
