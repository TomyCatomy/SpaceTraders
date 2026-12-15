"""An exploration's members protocol (runtime/state/protocol.py): every ship is a `probe`, live.

A joining probe is read (where it is) in the next planning round and then treated like a seed probe. A leaving probe
stops being claimed at once; what it is doing (a trip, a scouting leg, a purchase) is not cut short: that child holds
its own lease until it ends, so the probe is `finishing` while it has one, and then it is dropped for good."""
from typing import Any

from runtime.state import Member, Removal, RoleSpec
from runtime.state.members import NotAPool


class ExploreMembers:
    """Mixed into ExploreState."""

    def members(self) -> list[Member]:
        live = {p.ship for p in self.fleet.values() if p.step.value != "LOST"}  # a probe given up is not claimed
        ships = [p for p in self.probes if p in live or p not in self.fleet] + [p for p in live if p not in self.probes]
        return [Member(ship=x, role="probe") for x in ships]

    def roles(self) -> dict[str, RoleSpec]:
        return {"probe": RoleSpec(min=1)}

    def check_add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        if self.finished:
            raise NotAPool(f"exploration {self.actor_id} has ended")
        super().check_add_members(role, ships, site=site, **kw)

    def add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        self.check_add_members(role, ships, site=site, **kw)
        self.probes = [*self.probes, *ships]
        for ship in ships:
            self.fleet.pop(ship, None)  # a probe given up earlier is read again (the planning round does)

    def remove_members(self, role=None, ships=None, count=None, *, finish_task=False, **kw: Any) -> Removal:
        picked = self.pick_members(role, ships, count)
        busy = []
        for ship in picked:
            if ship in self.fleet:
                probe = self.fleet[ship]
                probe.removed, probe.step = True, type(probe.step).LOST
                if probe.child:
                    busy.append(ship)
        self.probes = [p for p in self.probes if p not in picked]
        return Removal(removed=picked, finishing=busy)
