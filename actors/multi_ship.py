"""
Multi-ship actors: one actor template run on a changing set of ships.

A `MultiShipState` (kind `multi_ship`) is a pool. It is created with an actor `template` (any state with a `ship`
field) and ship `prerequisites` (`ShipPrerequisites`: what a ship must have to join), and from then on ships are
added to it and taken from it while it runs, through `MultiShipControl`:

- `add_ships(actor_id, ids)`: the ships join the pool; it leases them at once and starts a copy of the template on
  each (`with_ship`).
- `remove_ships(actor_id, ids)`: those ships leave the pool; their running copies are cancelled. Returns the ids.
- `remove_ship_count(actor_id, n)`: `n` ships leave the pool, chosen by the pool (idle ones first, then the most
  recently added); returns their ids.

When a remove returns, the ships are free: no actor holds a lease on them, so the caller can hand them to another
actor (or another pool) at once. Every erroneous call raises an `AllocationError` and changes nothing (all or
nothing): an unknown ship, a ship that does not meet the prerequisites, a ship another actor holds (`ShipLeased`), a
ship already in the pool, removing a ship the pool does not hold (`ShipNotHeld`), removing more ships than it holds
(`NotEnoughShips`), a negative count, duplicate ids, or an actor that is not a running pool.

Each ship runs its copy of the template as a spawned child (`Spawn(wait="any")`), so the pool wakes whenever one
finishes: DONE starts a new copy at once (`repeat=True`, the default; with `repeat=False` the ship stays in the pool,
idle); FAILED restarts it after a backoff (1 min, 2, 4 ... 1 h) up to `max_restarts` times in a row, then the ship
stays idle (`stalled`, with the reason); a copy cancelled on its own leaves the ship idle too. Idle ships are still the
pool's (leased by it) until removed. The pool itself runs until cancelled (cancelling it cancels the copies), or,
with `finish_when_idle`, until every ship in it is idle for good (with `repeat=False`: the template ran once on each).

How the interface works: each call is one `Supervisor.update` change, applied between two of the pool's steps, that
checks everything, updates the pool's lease in the Supervisor's `LeaseTable` and the state together, and is saved
with the state (the store mirrors the lease in the same transaction). Changes are applied one at a time, so
concurrent calls cannot pick the same ship. The pool claims every ship in `ships` (`claims()`), so a ship is never
unleased between two copies of the template; the copies hold it too, lent by their parent (runtime/leases.py).
A removed ship's running copy is cancelled after the change (`Supervisor.cancel`, which waits until it stopped and
released its lease); until then its id stays in `dropped`, and a pool reloaded after a crash cancels what is left
there (`reconcile`), so a removed ship never keeps working for a pool that let it go.

The vision (docs/architecture.md, "Ship allocation"): an allocator moves ships between pools and jobs by a utility
score. This module is the mechanism it will use; there is no allocator yet.
"""
import asyncio
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, SerializeAsAny, field_validator

from actors.jobs import ShipInfo
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Outcome, Spawn, StepContext, actor_for
from runtime.leases import LeaseConflict, ship_lease
from runtime.parts import load_state, with_ship
from runtime.state import BaseState, Status, newly_finished_children
from runtime.supervisor import Supervisor

RESTART_BACKOFF = timedelta(minutes=1)
MAX_RESTART_BACKOFF = timedelta(hours=1)


def restart_backoff(restarts: int) -> timedelta:
    """How long a pool waits before restarting the copy of a ship that has been restarted `restarts` times in a row."""
    return min(MAX_RESTART_BACKOFF, RESTART_BACKOFF * 2 ** restarts)


# --- errors ----------------------------------------------------------------------------------------------------------

class AllocationError(ValueError):
    """An erroneous add or remove; nothing was changed."""


class NotAPool(AllocationError):
    """The actor is unknown, not a multi-ship actor, or not running."""


class UnknownShip(AllocationError):
    """No such ship in the fleet."""


class PrerequisitesNotMet(AllocationError):
    """The ship does not meet the pool's prerequisites."""


class ShipLeased(AllocationError):
    """Another actor holds the ship."""


class ShipAlreadyHeld(AllocationError):
    """The ship is already in this pool."""


class ShipNotHeld(AllocationError):
    """The ship is not in this pool."""


class NotEnoughShips(AllocationError):
    """Asked to remove more ships than the pool holds."""


# --- prerequisites -------------------------------------------------------------------------------------------------

class ShipPrerequisites(BaseModel):
    """What a ship must have to join a pool. Every given condition must hold; an empty one always does."""
    roles: list[str] = []  # registration role is one of these, e.g. ["HAULER", "COMMAND"]
    frames: list[str] = []  # frame symbol is one of these
    mounts: list[str] = []  # for each entry, some mount whose symbol starts with it, e.g. "MOUNT_MINING_LASER"
    system: str | None = None
    min_cargo_capacity: int = 0
    min_fuel_capacity: int = 0
    can_survey: bool | None = None  # True: needs a surveyor mount; False: must have none

    def problems(self, ship: ShipInfo) -> list[str]:
        """Why `ship` does not qualify; empty when it does."""
        out = []
        if self.roles and ship.role not in self.roles:
            out.append(f"role {ship.role} not in {self.roles}")
        if self.frames and ship.frame not in self.frames:
            out.append(f"frame {ship.frame} not in {self.frames}")
        for mount in self.mounts:
            if not any(m.startswith(mount) for m in ship.mounts):
                out.append(f"no {mount} mount")
        if self.system is not None and ship.system != self.system:
            out.append(f"in {ship.system}, not {self.system}")
        if ship.cargo_capacity < self.min_cargo_capacity:
            out.append(f"cargo capacity {ship.cargo_capacity} < {self.min_cargo_capacity}")
        if ship.fuel_capacity < self.min_fuel_capacity:
            out.append(f"fuel capacity {ship.fuel_capacity} < {self.min_fuel_capacity}")
        if self.can_survey is not None and ship.can_survey != self.can_survey:
            out.append("no surveyor mount" if self.can_survey else "has a surveyor mount")
        return out


# --- the actor -------------------------------------------------------------------------------------------------------

class PoolPhase(StrEnum):
    RUN = "RUN"  # take finished copies, start copies for ships that need one, wait


class MultiShipState(BaseState):
    kind: Literal["multi_ship"] = "multi_ship"
    phase: PoolPhase = PoolPhase.RUN

    template: SerializeAsAny[BaseState]  # run once per ship, with `ship` filled in
    prerequisites: ShipPrerequisites = ShipPrerequisites()
    repeat: bool = True  # start a new copy when one finishes DONE
    max_restarts: int = 3  # restarts of a failed copy in a row before its ship stays idle
    # End DONE once the pool holds ships and every one is idle for good (stalled). With `repeat=False`: run the
    # template once on each ship. Off by default: a pool waits for ships to be added or removed until cancelled.
    finish_when_idle: bool = False

    ships: list[str] = []  # the pool, in the order added
    running: dict[str, str] = {}  # ship -> actor id of its running copy
    restart_at: dict[str, datetime] = {}  # ship -> when its failed copy is restarted
    restarts: dict[str, int] = {}  # ship -> restarts in a row (reset when a copy ends DONE)
    stalled: dict[str, str] = {}  # ship -> why it is idle (no copy, none due); cleared when it leaves the pool
    problems: dict[str, str] = {}  # ship -> why its last copy failed
    dropped: list[str] = []  # actor ids of the running copies of removed ships, until they have ended
    completed: int = 0  # copies that ended DONE

    @field_validator("template", mode="before")
    @classmethod
    def _load_template(cls, value: Any) -> Any:
        return load_state(value)

    def claims(self) -> set[str]:
        return {ship_lease(ship) for ship in self.ships}

    def pending_parts(self) -> list[BaseState]:
        return [self.template]

    def idle(self) -> list[str]:
        """Ships with no running copy (stalled or waiting for a restart), in pool order."""
        return [ship for ship in self.ships if ship not in self.running]


def _ship_of(s: MultiShipState, child_id: str) -> str | None:
    return next((ship for ship, running in s.running.items() if running == child_id), None)


async def pool_run(s: MultiShipState, ctx: StepContext) -> Outcome:
    now = ctx.clock.now()
    for child in newly_finished_children(s, BaseState, allow_failed=True):
        if child.actor_id in s.dropped:  # its ship was removed
            s.dropped.remove(child.actor_id)
            continue
        ship = _ship_of(s, child.actor_id)
        if ship is None:
            continue
        del s.running[ship]
        if child.status is Status.DONE:
            s.completed += 1
            s.restarts[ship] = 0
            if not s.repeat:
                s.stalled[ship] = "done (repeat is off)"
        elif child.status is Status.CANCELLED:
            s.stalled[ship] = "its copy was cancelled"
        else:
            s.problems[ship] = child.last_error or "failed"
            restarts = s.restarts.get(ship, 0)
            if restarts >= s.max_restarts:
                s.stalled[ship] = f"failed after {restarts} restarts in a row: {s.problems[ship]}"
            else:
                s.restart_at[ship] = now + restart_backoff(restarts)
    due = _due(s, now)
    for ship in due:
        if s.restart_at.pop(ship, None) is not None:
            s.restarts[ship] = s.restarts.get(ship, 0) + 1
    copies = [with_ship(s.template, ship) for ship in due]
    for ship, copy in zip(due, copies):
        s.running[ship] = copy.actor_id
    if s.finish_when_idle and s.ships and all(ship in s.stalled for ship in s.ships) and not s.dropped:
        return None
    _schedule(s, now)
    return Spawn(copies, then=PoolPhase.RUN, wait="any") if copies else PoolPhase.RUN


def _due(s: MultiShipState, now: datetime) -> list[str]:
    """Ships that need a copy started now: no running copy, not stalled, no restart pending later."""
    return [ship for ship in s.ships
            if ship not in s.running and ship not in s.stalled and s.restart_at.get(ship, now) <= now]


def _schedule(s: MultiShipState, now: datetime) -> None:
    """Wait for a nudge (ships added between steps: MultiShipControl nudges the pool), a copy ending, or the next
    restart; at once if a ship needs a copy now."""
    s.awaiting_nudge = True
    times = list(s.restart_at.values()) + ([now] if _due(s, now) else [])
    s.busy_until = min(times) if times else None


async def reconcile_pool(s: MultiShipState, ctx: StepContext) -> None:
    """Restore the timers (a reconcile clears `busy_until` and `awaiting_nudge`; a ship added just before a crash may
    have no copy yet), and cancel the copies of removed ships that a crash left running (their ships left the pool,
    so nothing else stops them)."""
    _schedule(s, ctx.clock.now())
    if s.dropped and ctx.supervisor is not None:
        await asyncio.gather(*(ctx.supervisor.cancel(child) for child in list(s.dropped)))


class MultiShipActor(Actor[MultiShipState]):
    """Steps only spawn (the copies make the requests); reconcile restores the timer and finishes removals."""
    State = MultiShipState
    steps = {PoolPhase.RUN: pool_run}
    priority = Priority.INCOME
    reconcile = staticmethod(reconcile_pool)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


# --- the interface ---------------------------------------------------------------------------------------------------

def _ids(ships: str | Iterable[str]) -> list[str]:
    ids = [ships] if isinstance(ships, str) else list(ships)
    duplicates = sorted({ship for ship in ids if ids.count(ship) > 1})
    if duplicates:
        raise AllocationError(f"ships given more than once: {duplicates}")
    return ids


def _pool(state: BaseState) -> MultiShipState:
    if not isinstance(state, MultiShipState):
        raise NotAPool(f"actor {state.actor_id} is a {state.kind}, not a multi-ship actor")
    if state.finished:
        raise NotAPool(f"actor {state.actor_id} has finished ({state.status})")
    return state


def _lease(supervisor: Supervisor, s: MultiShipState, claims: set[str]) -> None:
    try:
        supervisor.leases.lease(s.actor_id, s.parent_id, claims)
    except LeaseConflict as error:
        raise ShipLeased(str(error)) from error


def _drop(s: MultiShipState, ships: list[str]) -> list[str]:
    """Take `ships` out of the pool's state; returns the ids of their running copies (to cancel)."""
    copies = []
    for ship in ships:
        s.ships.remove(ship)
        for record in (s.restart_at, s.restarts, s.stalled, s.problems):
            record.pop(ship, None)
        copy = s.running.pop(ship, None)
        if copy is not None:
            s.dropped.append(copy)
            copies.append(copy)
    return copies


def removal_order(s: MultiShipState) -> list[str]:
    """Which ships `remove_ship_count` takes first: stalled ones, then those waiting for a restart, then running ones,
    most recently added first within each group."""
    newest_first = list(reversed(s.ships))
    return ([ship for ship in newest_first if ship in s.stalled]
            + [ship for ship in newest_first if ship not in s.stalled and ship not in s.running]
            + [ship for ship in newest_first if ship in s.running])


class MultiShipControl:
    """
    Starts multi-ship actors and moves ships in and out of them. `fleet` returns the fleet as the caller knows it
    (symbol -> ShipInfo, e.g. the dispatcher's last scan); ships not in it are unknown. Every method raises an
    `AllocationError` on an erroneous request and then has changed nothing.
    """

    def __init__(self, supervisor: Supervisor, fleet: Callable[[], Mapping[str, ShipInfo]]):
        self._supervisor = supervisor
        self._fleet = fleet

    def start(self, template: BaseState, prerequisites: ShipPrerequisites | None = None,
              ships: str | Iterable[str] = (), **options: Any) -> str:
        """Start a pool running `template` on each ship that joins it, with `ships` in it from the start. `options`
        are other `MultiShipState` fields (`repeat`, `max_restarts`). Returns its actor id."""
        if "ship" not in type(template).model_fields:
            raise AllocationError(f"template {template.kind} has no `ship` field")
        actor_for(template)  # raises LookupError for a kind without an actor
        prerequisites = prerequisites or ShipPrerequisites()
        ids = _ids(ships)
        self._check_fleet(ids, prerequisites)
        state = MultiShipState(template=template, prerequisites=prerequisites, ships=ids, **options)
        try:
            self._supervisor.add(state)
        except LeaseConflict as error:
            raise ShipLeased(str(error)) from error
        return state.actor_id

    async def add_ships(self, actor_id: str, ships: str | Iterable[str]) -> list[str]:
        """Add ships to a running pool, which leases them at once and starts the template on each. Returns them."""
        ids = _ids(ships)

        def change(state: BaseState) -> None:
            s = _pool(state)
            self._check_fleet(ids, s.prerequisites)
            held = sorted(set(ids) & set(s.ships))
            if held:
                raise ShipAlreadyHeld(f"already in pool {s.actor_id}: {held}")
            _lease(self._supervisor, s, s.tree_claims() | {ship_lease(ship) for ship in ids})
            s.ships += ids

        await self._update(actor_id, change)
        self._supervisor.nudge(actor_id)  # a pool waiting on its copies looks at its ships now
        return ids

    async def remove_ships(self, actor_id: str, ships: str | Iterable[str]) -> list[str]:
        """Take the given ships out of a running pool, cancelling their copies. When it returns, nothing holds them."""
        ids = _ids(ships)

        def pick(s: MultiShipState) -> list[str]:
            missing = sorted(set(ids) - set(s.ships))
            if missing:
                raise ShipNotHeld(f"not in pool {s.actor_id}: {missing}")
            return ids

        return await self._remove(actor_id, pick)

    async def remove_ship_count(self, actor_id: str, count: int) -> list[str]:
        """Take `count` ships out of a running pool (see `removal_order`), cancelling their copies. Returns their
        ids; when it returns, nothing holds them."""
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise AllocationError(f"count must be a non-negative integer, not {count!r}")

        def pick(s: MultiShipState) -> list[str]:
            if count > len(s.ships):
                raise NotEnoughShips(f"pool {s.actor_id} holds {len(s.ships)} ship(s), cannot remove {count}")
            return removal_order(s)[:count]

        return await self._remove(actor_id, pick)

    def ships(self, actor_id: str) -> list[str]:
        """The ships of a pool, in the order added."""
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAPool(f"no actor {actor_id}")
        return list(_pool(state).ships)

    # --- internals -----------------------------------------------------------------------------------------------

    def _check_fleet(self, ids: list[str], prerequisites: ShipPrerequisites) -> None:
        fleet = self._fleet()
        unknown = [ship for ship in ids if ship not in fleet]
        if unknown:
            raise UnknownShip(f"no such ship(s): {unknown}")
        unfit = {ship: problems for ship in ids if (problems := prerequisites.problems(fleet[ship]))}
        if unfit:
            raise PrerequisitesNotMet("; ".join(f"{ship}: {', '.join(p)}" for ship, p in unfit.items()))

    async def _remove(self, actor_id: str, pick: Callable[[MultiShipState], list[str]]) -> list[str]:
        removed: list[str] = []
        copies: list[str] = []

        def change(state: BaseState) -> None:
            s = _pool(state)
            ships = pick(s)
            copies[:] = _drop(s, ships)
            removed[:] = ships
            _lease(self._supervisor, s, s.tree_claims())  # shrinks: never conflicts

        await self._update(actor_id, change)
        await asyncio.gather(*(self._supervisor.cancel(copy) for copy in copies))
        return removed

    async def _update(self, actor_id: str, change: Callable[[BaseState], None]) -> None:
        # Only running pools: the change edits the live lease table, which a stored actor without a task is not in.
        if not self._supervisor.is_running(actor_id):
            state = self._supervisor.get(actor_id)
            raise NotAPool(f"actor {actor_id} is not running" if state is not None else f"no actor {actor_id}")
        await self._supervisor.update(actor_id, change)
