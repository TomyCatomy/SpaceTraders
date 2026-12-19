"""An extraction's members protocol (runtime/state/protocol.py): ships by role (and site), wrapping the changes of
changes.py / moves.py; the cache lookups a new site needs (markets to sell at, whether it is far) are made here."""
from collections.abc import Collection, Mapping
from datetime import datetime
from typing import Any

from actors.extract import MINE
from actors.extraction.reach import site_drift
from actors.extraction.sell_here import resolve_sell_at
from actors.extraction.site import AUTO, HERE
from actors.multi_ship import AllocationError, ShipNotHeld
from runtime.cache import system_of
from runtime.state import Member, Removal, RoleSpec
from runtime.state.borrow import cut_field
from runtime.state.members import NotEnoughShips


def sell_at_for(s, reader: Any, now: datetime, waypoint: str | None, mode: str | None, sale: str | None,
                existing: bool = False) -> list[str]:
    """The markets a new site selling here or auto sells at, from the cache (none for an existing site unless
    `existing`)."""
    if (sale or "").lower() not in (HERE, AUTO) or waypoint is None or (s.site_of(waypoint) and not existing):
        return []
    return resolve_sell_at(reader, s.system or system_of(waypoint), waypoint, (mode or MINE).upper(), now)


def drift_for(s, reader: Any, fleet: Mapping[str, Any], site: str | None, ships: list[str], drift: bool | None,
              role: str) -> bool:
    """Whether `site` needs drift for `ships` (reach.py); a transport has no site."""
    if site is None or role == "transport":
        return bool(drift)
    return site_drift(reader, s.system or system_of(site), site, [fleet[x] for x in ships if x in fleet], drift)


class ExtractionMembers:
    """Mixed into ExtractionState. Keywords: `mode`, `sale`, `drift` (as for AddExtractionShips), `reader`, `now`,
    `fleet` (from MembersControl)."""

    def member_label(self) -> str:
        return "extraction"

    def members(self) -> list[Member]:
        members = [Member(ship=t, role="transport", lent=t in self.borrowed) for t in self.transports]
        for site in self.sites:
            w = site.waypoint
            members += [Member(ship=x, role="extractor", site=w) for x in site.extractors]
            singles = (("store", site.store), ("surveyor", site.surveyor))
            members += [Member(ship=x, role=role, site=w) for role, x in singles if x]
            members += [Member(ship=x, role="retiring", site=w) for x in site.retiring]
        return members

    def roles(self) -> dict[str, RoleSpec]:
        return {"extractor": RoleSpec(min=1, site=True), "transport": RoleSpec(),
                "store": RoleSpec(max=1, site=True), "surveyor": RoleSpec(max=1, site=True)}

    def _add_role(self, role: str, ships: list[str], site: str | None, kw: dict[str, Any]):
        reader, now, fleet = kw.get("reader"), kw.get("now"), kw.get("fleet") or {}
        mode, sale = kw.get("mode"), kw.get("sale")
        sell_at = sell_at_for(self, reader, now, site, mode, sale)
        far = drift_for(self, reader, fleet, site, ships, kw.get("drift"), role)
        from actors.extraction.changes import AddRole  # changes.py imports the state, which mixes this in
        return AddRole(lambda *_: None, role, ships, site, mode, sale, sell_at, far)

    def check_add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        super().check_add_members(role, ships, site=site, **kw)
        if ships:
            self._add_role(role, list(ships), site, kw).check(self)

    def add_members(self, role, ships, *, site=None, **kw: Any) -> None:
        super().check_add_members(role, ships, site=site, **kw)
        self._add_role(role, list(ships), site, kw)(self)

    def pick_members(self, role=None, ships=None, count=None) -> list[str]:
        if ships is None:
            return self._pick_count(role, count)
        missing = sorted(set(ships) - set(self.all_ships()))
        if missing:
            raise ShipNotHeld(f"not in extraction {self.actor_id}: {missing}")
        return list(ships)

    def _pick_count(self, role: str | None, count: int | None) -> list[str]:
        """`count` own ships of `role` (newest first; lent ones are the dispatcher's, `pick_with_lent`)."""
        if role is None or role not in ("extractor", "transport"):
            raise AllocationError("an extraction removes a count of one role: give `role` extractor or transport "
                                  "(or name the ships)")
        own = [m.ship for m in reversed(self.members()) if m.role == role and not m.lent]
        if isinstance(count, bool) or not isinstance(count, int) or count < 0 or count > len(own):
            raise NotEnoughShips(f"extraction {self.actor_id} has {len(own)} own {role}(s): cannot remove {count!r}")
        return own[:count]

    def remove_members(self, role=None, ships=None, count=None, *, finish_task=False, **kw: Any) -> Removal:
        from actors.extraction.changes import Remove
        change = Remove(self.pick_members(role, ships, count))
        change(self)
        return Removal(removed=change.ships, finishing=change.finishing)

    def cut_borrow(self, ships: list[str]):
        """A borrowed transport taken away lowers `transports_wanted` (a store goes with its site's `want_store`)."""
        return cut_field(self, [x for x in ships if x in self.transports], "transports_wanted")

    def move_members(self, ships: list[str], *, site: str | None = None, **kw: Any) -> None:
        reader, now, fleet = kw.get("reader"), kw.get("now"), kw.get("fleet") or {}
        mode, sale = kw.get("mode"), kw.get("sale")
        sell_at = sell_at_for(self, reader, now, site, mode, sale)
        far = drift_for(self, reader, fleet, site, ships, kw.get("drift"), "extractor")
        from actors.extraction.moves import MoveExtractors
        MoveExtractors(ships, site, mode, sale, sell_at, far)(self)

    def dependents(self, ships: Collection[str]) -> list[str]:
        from actors.extraction.closing import stranded
        return stranded(self, ships)
