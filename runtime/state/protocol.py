"""The members protocol on BaseState: who is in an operation, and how ships join and leave it (design 4.4)."""
from collections.abc import Callable, Collection, Mapping
from typing import Any

from runtime.leases import SHIP_PREFIX
from runtime.state.members import (
    AllocationError,
    Member,
    PrerequisitesNotMet,
    ReceiverRefuses,
    Removal,
    RoleNotLive,
    RoleSpec,
    ShipAlreadyHeld,
    ShipBusy,
    ShipNotHeld,
    UnknownShip,
)


class MembersProtocol:
    """
    Mixed into BaseState. An operation's top-level state says which ships it has (`members`) and which roles take
    ships (`roles`), and changes them in a `Supervisor.update` change (`runtime/control`'s MembersControl runs it,
    leases the result and nudges): `check_add_members` and `add_members` (a refused request changes nothing),
    `pick_members` and `remove_members`, `move_members` (within the operation). Extra arguments arrive as keywords:
    `fleet` (symbol -> ShipInfo as the caller knows it), `reader` (the cache's), `now`, and the kind's own.
    The defaults take no ships: `roles()` is empty.
    """
    member_role = "ship"  # the role of the ships a plain state's leases show (`members()` default)

    def members(self) -> list[Member]:
        """The ships this operation works with, by role: by default its ship leases, all in `member_role`."""
        ships = sorted(c.removeprefix(SHIP_PREFIX) for c in self.tree_claims() if c.startswith(SHIP_PREFIX))
        return [Member(ship=ship, role=self.member_role) for ship in ships]

    def roles(self) -> dict[str, RoleSpec]:
        return {}

    def member_label(self) -> str:
        """What a handover reports as the receiver ("pool", "extraction", else "operation")."""
        return "operation"

    def check_add_members(self, role: str | None, ships: Collection[str], *, site: str | None = None,
                          **kw: Any) -> None:
        """Raise an AllocationError unless `ships` (none: only the receiver) may join as `role` (at `site`) now."""
        spec = self._role_spec(role)
        if spec.site and site is None:
            raise AllocationError(f"a {role or self._only_role()} needs a site")
        fleet = kw.get("fleet")
        if fleet is not None and ships:
            check_fleet(fleet, list(ships), spec)
        taken = sorted(set(ships) & {m.ship for m in self.members()})
        if taken:
            raise ShipAlreadyHeld(f"already in {self.kind} {self.actor_id}: {taken}")

    def _only_role(self) -> str | None:
        live = [name for name, spec in self.roles().items() if spec.live]
        return live[0] if len(live) == 1 else None

    def _role_spec(self, role: str | None) -> RoleSpec:
        roles = self.roles()
        live = {name: spec for name, spec in roles.items() if spec.live}
        if not live:
            raise ReceiverRefuses(f"actor {self.actor_id} ({self.kind}) does not take ships")
        role = role if role is not None else self._only_role()
        if role is None:
            raise AllocationError(f"{self.kind} {self.actor_id} needs a role ({', '.join(live)})")
        if role in roles and role not in live:
            raise RoleNotLive(f"role {role} of {self.kind} {self.actor_id} cannot change while it runs")
        if role not in live:
            raise AllocationError(f"role must be one of {tuple(live)}, not {role!r}")
        return live[role]

    def add_members(self, role: str | None, ships: list[str], *, site: str | None = None, **kw: Any) -> None:
        """Add `ships` (after `check_add_members`; kinds that take ships override this)."""
        self.check_add_members(role, ships, site=site, **kw)
        raise RoleNotLive(f"{self.kind} {self.actor_id} cannot take ships")

    def pick_members(self, role: str | None = None, ships: list[str] | None = None,
                     count: int | None = None) -> list[str]:
        """The ships a removal is about: the given ones (each must be a member), or `count` of them, newest first."""
        present = [m.ship for m in self.members() if not m.lent and (role is None or m.role == role)]
        if ships is None:
            if count is None or count < 0 or count > len(present):
                raise AllocationError(f"cannot remove {count} of {len(present)} ship(s) of {self.actor_id}")
            return list(reversed(present))[:count]
        missing = sorted(set(ships) - set(present))
        if missing:
            raise ShipNotHeld(f"not in {self.kind} {self.actor_id}: {missing}")
        return list(ships)

    def remove_members(self, role: str | None = None, ships: list[str] | None = None, count: int | None = None, *,
                       finish_task: bool = False, **kw: Any) -> Removal:
        """Take ships out (`finish_task`: a ship in the middle of a task ends it first, where that is a thing)."""
        self.pick_members(role, ships, count)
        raise RoleNotLive(f"{self.kind} {self.actor_id} cannot release ships while it runs")

    def release_loans(self, ships: list[str], *, finish: bool = True, **kw: Any) -> Removal:
        """Give back ships this operation borrowed (also while it is paused): one in the middle of a lot for it
        finishes the lot first (`Removal.finishing`; nothing aboard is stranded), or with `finish=False` the
        request is refused (`ShipBusy`) before anything changes. Kinds that borrow in another way override
        `release_borrowed`. The operator took them away, so the operation's `borrow` falls by as many (`cut_borrow`,
        `Removal.note`): it must not borrow replacements. A loan that ends by itself never comes through here."""
        if not finish:
            from runtime.state.copying import copy_state
            if copy_state(self).release_borrowed(ships, **kw).finishing:
                raise ShipBusy(f"{ships} are busy with a lot of {self.actor_id}: remove them (they finish it first)")
        cut = self.cut_borrow(ships)
        removal = self.release_borrowed(ships, **kw)
        removal.note = cut()
        return removal

    def cut_borrow(self, ships: list[str]) -> Callable[[], str | None]:
        """Before `ships` are released: a function that lowers this operation's live `borrow` (never below 0) by
        their number, and says so (None: nothing to lower, the kind does not borrow)."""
        return lambda: None

    def release_borrowed(self, ships: list[str], **kw: Any) -> Removal:
        """Take borrowed `ships` out (default: as ordinary members, `remove_members`)."""
        return self.remove_members(None, ships, None, finish_task=True, **kw)

    def move_members(self, ships: list[str], *, site: str | None = None, **kw: Any) -> None:
        """Move ships to another site of this operation (only kinds with sites)."""
        raise RoleNotLive(f"{self.kind} {self.actor_id} has no sites to move ships between")

    def dependents(self, ships: Collection[str]) -> list[str]:
        """Members that lose their reason to stay if `ships` leave (a site's store when its extractors go)."""
        return []


def check_fleet(fleet: Mapping[str, Any], ships: list[str], spec: RoleSpec) -> None:
    """Every ship is in the fleet (as the caller knows it) and meets the role's prerequisites."""
    unknown = [ship for ship in ships if ship not in fleet]
    if unknown:
        raise UnknownShip(f"no such ship(s): {unknown}")
    if spec.prerequisites is None:
        return
    unfit = {ship: problems for ship in ships if (problems := spec.prerequisites.problems(fleet[ship]))}
    if unfit:
        raise PrerequisitesNotMet("; ".join(f"{ship}: {', '.join(p)}" for ship, p in unfit.items()))
