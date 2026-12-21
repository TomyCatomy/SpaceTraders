"""MembersControl: ships into, out of and within any running operation, through its members protocol."""
import asyncio
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from actors.members.release import release_copy
from runtime.leases import LeaseConflict, ship_lease
from runtime.state import BaseState
from runtime.state.members import AllocationError, NotAPool, Removal, ShipLeased
from runtime.supervisor import Supervisor


class MembersControl:
    """
    Adds, removes and moves ships of a running top-level actor by role, whatever its kind (pool, extraction,
    contract, gate, explore): each call is one `Supervisor.update` change that checks everything on the actor's own
    state (`BaseState.check_add_members` ...), checks the lease table, changes the state and the lease together, and
    is saved with the state. `fleet` returns the fleet as the caller knows it (symbol -> ShipInfo, e.g. the
    dispatcher's last scan); ships not in it are unknown. Every method raises an `AllocationError` on an erroneous
    request and then has changed nothing.
    """

    def __init__(self, supervisor: Supervisor, fleet: Callable[[], Mapping[str, Any]]):
        self._supervisor = supervisor
        self._fleet = fleet

    def state(self, actor_id: str) -> BaseState:
        """The running top-level actor `actor_id`; NotAPool if there is none (a stored one has no live leases)."""
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAPool(f"no actor {actor_id}")
        if state.finished or not self._supervisor.is_running(actor_id):
            raise NotAPool(f"actor {actor_id} is not running")
        return state

    def check_add(self, actor_id: str, role: str | None, ships: str | Iterable[str], *, site: str | None = None,
                  **kw: Any) -> None:
        """What `add` will check, on the committed state and without changing anything."""
        state = self.state(actor_id)
        state.check_add_members(role, _ids(ships), site=site, **self._context(kw))

    def pick(self, actor_id: str, role: str | None = None, ships: list[str] | None = None,
             count: int | None = None) -> list[str]:
        """The ships a removal of `ships`, or of `count` ships (the operation picks), would take."""
        return self.state(actor_id).pick_members(role, ships, count)

    def dependents(self, actor_id: str, ships: Iterable[str]) -> list[str]:
        """The members that lose their reason to stay if `ships` leave."""
        return self.state(actor_id).dependents(_ids(ships))

    async def add(self, actor_id: str, role: str | None, ships: str | Iterable[str], *, site: str | None = None,
                  **kw: Any) -> list[str]:
        """Add `ships` as `role` (at `site`): they are leased at once. Returns them."""
        ids = _ids(ships)
        self.state(actor_id)
        await self._supervisor.update(actor_id, _Add(self._supervisor, role, ids, site, self._context(kw)))
        self._supervisor.nudge(actor_id)  # an operation waiting on its ships looks at them now
        return ids

    async def remove(self, actor_id: str, role: str | None = None, ships: str | Iterable[str] | None = None,
                     count: int | None = None, *, finish_task: bool = False, wait: bool = True,
                     **kw: Any) -> Removal:
        """Take ships out (given, or `count` the operation picks). When it returns nothing holds them, except what
        `Removal.finishing` lists; with `wait=False` copies finishing their task are not waited for."""
        self.state(actor_id)
        change = _Remove(self._supervisor, role, None if ships is None else _ids(ships), count, finish_task, kw)
        await self._supervisor.update(actor_id, change)
        await asyncio.gather(*(release_copy(self._supervisor, copy, finish_task, wait)
                               for copy in change.removal.copies))
        self._supervisor.nudge(actor_id)
        return change.removal

    async def move(self, actor_id: str, ships: str | Iterable[str], site: str, **kw: Any) -> list[str]:
        """Ships go on to another site of the same operation (after their cycle, where the kind has cycles)."""
        ids = _ids(ships)
        self.state(actor_id)
        await self._supervisor.update(actor_id, _Move(ids, site, self._context(kw)))
        self._supervisor.nudge(actor_id)
        return ids

    def _context(self, kw: dict[str, Any]) -> dict[str, Any]:
        ctx = self._supervisor.ctx
        context = {"fleet": self._fleet(), "reader": getattr(ctx.cache, "reader", None), "now": ctx.clock.now()}
        return context | {key: value for key, value in kw.items() if value is not None}


def _ids(ships: str | Iterable[str]) -> list[str]:
    ids = [ships] if isinstance(ships, str) else list(ships)
    duplicates = sorted({ship for ship in ids if ids.count(ship) > 1})
    if duplicates:
        raise AllocationError(f"ships given more than once: {duplicates}")
    return ids


def _lease(supervisor: Supervisor, state: BaseState, claims: set[str]) -> None:
    try:
        supervisor.leases.lease(state.actor_id, state.parent_id, claims)
    except LeaseConflict as error:
        raise ShipLeased(str(error)) from error


@dataclass
class _Add:
    supervisor: Supervisor
    role: str | None
    ships: list[str]
    site: str | None
    kw: dict[str, Any]

    def __call__(self, state: BaseState) -> None:
        state.check_add_members(self.role, self.ships, site=self.site, **self.kw)
        claims = state.tree_claims() | {ship_lease(ship) for ship in self.ships}
        conflicts = self.supervisor.leases.conflicts(state.actor_id, state.parent_id, claims)
        if conflicts:
            raise ShipLeased(f"{conflicts[0][0]} is held by actor {conflicts[0][1]}")
        state.add_members(self.role, self.ships, site=self.site, **self.kw)
        _lease(self.supervisor, state, state.tree_claims())


@dataclass
class _Remove:
    supervisor: Supervisor
    role: str | None
    ships: list[str] | None
    count: int | None
    finish_task: bool
    kw: dict[str, Any]
    removal: Removal = field(default_factory=Removal)

    def __call__(self, state: BaseState) -> None:
        self.removal = state.remove_members(self.role, self.ships, self.count, finish_task=self.finish_task, **self.kw)
        _lease(self.supervisor, state, state.tree_claims())  # shrinks: never conflicts


@dataclass
class _Move:
    ships: list[str]
    site: str
    kw: dict[str, Any]

    def __call__(self, state: BaseState) -> None:
        state.move_members(self.ships, site=self.site, **self.kw)
