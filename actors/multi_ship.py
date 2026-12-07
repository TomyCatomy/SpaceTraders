"""
Multi-ship actors: one actor template run once on each ship of a set that can change while it runs.

A `MultiShipState` (kind `multi_ship`) is a pool. It is created with an actor `template` (any state with a `ship`
field), ship `prerequisites` (`ShipPrerequisites`: what a ship must have to join) and its first ships, and runs a copy
of the template on each ship: a fresh copy of the template state with the ship filled in and a new actor id
(`with_ship`), spawned as its own child actor (`Spawn(wait="any")`, so the pool wakes whenever one ends). A copy runs
once and is not repeated; its ship then stays in the pool, idle, until the pool ends. The pool ends once every copy
has ended: DONE if all of its ships' copies ended DONE, else FAILED (each ship's outcome is in `outcomes`). Copies of
removed ships do not count. Cancelling the pool cancels its copies.

`CyclicalMultiShipState` (kind `multi_ship_cyclical`) only takes a `CyclicalState` template (actors/cyclical.py),
so each copy is one cycle of a ship's work. Each ship may get its own init actor (`inits`, given with `start_cyclical`
or `add_ships`), e.g. a trip from wherever that ship is to where the cycle starts; its copy runs it as the cycle's
`init` part (`prepare=INIT`). It is the base for running cyclical actors on several ships: deciding
whether and how a ship runs another cycle will move from the cyclical actor to this pool (see docs/architecture.md).

`MultiShipControl` moves ships in and out of running pools:
- `add_ships(actor_id, ids)`: the ships join; the pool leases them at once and starts a copy on each.
- `remove_ships(actor_id, ids)` / `remove_ship_count(actor_id, n)`: ships leave (by count the pool picks:
  `removal_order`); returns their ids. Their running copies are cancelled, except with `allow_finish_task=True`
  (cyclical pools only): a copy that is in the middle of its task (the cycle's main actor) when its ship is picked is
  let finish the task, and the cycle then ends. The call returns once every removed ship is free (no actor holds a
  lease on it), so the caller can hand them to another actor at once; with a task finishing, that can take as long
  as the task.

Every erroneous call raises an `AllocationError` and changes nothing (all or nothing): an unknown ship, a ship that
does not meet the prerequisites, a ship another actor holds (`ShipLeased`), a ship already in the pool, removing a
ship the pool does not hold (`ShipNotHeld`), removing more ships than it holds (`NotEnoughShips`), a negative count,
duplicate ids, `allow_finish_task` on a pool that is not cyclical, or an actor that is not a running pool.

How the interface works: each call is one `Supervisor.update` change, applied between two of the pool's steps, that
checks everything, updates the pool's lease in the Supervisor's `LeaseTable` and the state together, and is saved
with the state (the store mirrors the lease in the same transaction). Changes are applied one at a time, so
concurrent calls cannot pick the same ship. The pool claims every ship in `ships` (`claims()`), and its copies hold
them on loan (runtime/leases.py). A removed ship's running copy is then released with a change of its own, applied
between two of the copy's steps, so whether it is in its task is decided at one point and cannot change meanwhile:
let finish (`request_stop`) or cancel. Until the pool sees that copy end, its id stays in `dropped` (with the flag);
a pool reloaded after a crash releases what is left there again (`reconcile`), so a removed ship never keeps working
for a pool that let it go.

The vision (docs/architecture.md, "Ship allocation by utility"): an allocator moves ships between pools and jobs by
a utility score. This module is the mechanism it will use; there is no allocator yet.
"""
import asyncio
from collections.abc import Callable, Iterable, Mapping
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, SerializeAsAny, field_validator

from actors.cyclical import CyclicalState, Prepare, request_stop
from actors.jobs import ShipInfo
from client.errors import is_permanent_error
from client.scheduler import Priority
from runtime.actor import Actor, Outcome, Spawn, StepContext, actor_for
from runtime.leases import LeaseConflict, ship_lease
from runtime.parts import load_state, with_ship
from runtime.state import BaseState, ChildFailed, Status, cancel_tree, newly_finished_children, running_children
from runtime.supervisor import Supervisor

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



# --- the actors ------------------------------------------------------------------------------------------------------

class PoolPhase(StrEnum):
    RUN = "RUN"  # take finished copies, start copies for ships that have none yet, wait
    END = "END"  # every copy has ended (their outcomes are saved): DONE, or FAILED if one did not end DONE


class MultiShipState(BaseState):
    kind: Literal["multi_ship"] = "multi_ship"
    phase: PoolPhase = PoolPhase.RUN

    template: SerializeAsAny[BaseState]  # run once per ship, with `ship` filled in
    prerequisites: ShipPrerequisites = ShipPrerequisites()

    ships: list[str] = []  # the pool, in the order added
    running: dict[str, str] = {}  # ship -> actor id of its running copy
    outcomes: dict[str, str] = {}  # ship -> how its copy ended ("DONE", "FAILED: ...", "CANCELLED: ..."); idle ships
    dropped: dict[str, bool] = {}  # running copies of removed ships -> allow_finish_task, until they have ended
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
        """Ships whose copy has ended, in pool order."""
        return [ship for ship in self.ships if ship in self.outcomes]

    def build_copy(self, ship: str) -> BaseState:
        """The copy of the template that `ship` runs: a fresh state with the ship filled in."""
        return with_ship(self.template, ship)

    def forget(self, ship: str) -> None:
        """Drop what the pool keeps about a ship that leaves it (its running copy is handled by the caller)."""
        self.outcomes.pop(ship, None)


class CyclicalMultiShipState(MultiShipState):
    """
    A pool whose template is a cyclical actor: each copy is one cycle on one ship. A ship may have its own init
    actor in `inits` (e.g. a trip from wherever it is to where the cycle starts): its copy runs that as its `init`
    part, with `prepare=INIT`, instead of the template's. Ships without one run the template as it is.
    """
    kind: Literal["multi_ship_cyclical"] = "multi_ship_cyclical"
    template: SerializeAsAny[CyclicalState]
    inits: dict[str, SerializeAsAny[BaseState]] = {}  # ship -> its own init actor (a template; `ship` is filled in)

    @field_validator("inits", mode="before")
    @classmethod
    def _load_inits(cls, value: Any) -> Any:
        return {ship: load_state(init) for ship, init in value.items()} if isinstance(value, dict) else value

    def build_copy(self, ship: str) -> BaseState:
        copy = with_ship(self.template, ship)
        init = self.inits.get(ship)
        if init is not None:
            copy.init = init.model_copy(deep=True)
            copy.prepare = Prepare.INIT
        return copy

    def forget(self, ship: str) -> None:
        super().forget(ship)
        self.inits.pop(ship, None)

    def pending_parts(self) -> list[BaseState]:
        return [self.template, *self.inits.values()]

    @field_validator("template", mode="before")
    @classmethod
    def _load_template(cls, value: Any) -> Any:
        value = load_state(value)
        if not isinstance(value, CyclicalState):
            kind = getattr(value, "kind", value)
            raise ValueError(f"a cyclical multi-ship actor needs a cyclical template, not {kind!r}")
        return value


def _ship_of(s: MultiShipState, child_id: str) -> str | None:
    return next((ship for ship, running in s.running.items() if running == child_id), None)


def _due(s: MultiShipState) -> list[str]:
    """Ships that have not run their copy yet."""
    return [ship for ship in s.ships if ship not in s.running and ship not in s.outcomes]


async def pool_run(s: MultiShipState, ctx: StepContext) -> Outcome:
    for child in newly_finished_children(s, BaseState, allow_failed=True):
        if s.dropped.pop(child.actor_id, None) is not None:  # its ship was removed
            continue
        ship = _ship_of(s, child.actor_id)
        if ship is None:
            continue
        del s.running[ship]
        if child.status is Status.DONE:
            s.completed += 1
            s.outcomes[ship] = "DONE"
        else:
            s.outcomes[ship] = f"{child.status}: {child.last_error}"
    due = _due(s)
    copies = [s.build_copy(ship) for ship in due]
    for ship, copy in zip(due, copies):
        s.running[ship] = copy.actor_id
    if not copies and not running_children(s):  # every copy has ended
        return PoolPhase.END
    s.awaiting_nudge = True  # ships added between steps wake the pool (MultiShipControl nudges it)
    return Spawn(copies, then=PoolPhase.RUN, wait="any") if copies else PoolPhase.RUN


async def pool_end(s: MultiShipState, ctx: StepContext) -> Outcome:
    failed = {ship: outcome for ship, outcome in s.outcomes.items() if outcome != "DONE"}
    if failed:
        raise ChildFailed("; ".join(f"{ship}: {outcome}" for ship, outcome in failed.items()))
    return None


async def reconcile_pool(s: MultiShipState, ctx: StepContext) -> None:
    """Wait for nudges again (a reconcile clears `awaiting_nudge`), but look at once if a ship added just before a
    crash has no copy yet. Release again the copies of removed ships that a crash may have left
    running (their ships left the pool, so nothing else stops them)."""
    if _due(s):
        s.busy_until = ctx.clock.now()
    s.awaiting_nudge = True
    if s.dropped and ctx.supervisor is not None:
        await asyncio.gather(*(release_copy(ctx.supervisor, copy, allow, wait=False)
                               for copy, allow in list(s.dropped.items())))


class MultiShipActor(Actor[MultiShipState]):
    """Steps only spawn (the copies make the requests); reconcile finishes removals."""
    State = MultiShipState
    steps = {PoolPhase.RUN: pool_run, PoolPhase.END: pool_end}
    priority = Priority.INCOME
    reconcile = staticmethod(reconcile_pool)

    @staticmethod
    def is_permanent(error: Exception) -> bool:
        return is_permanent_error(error)


class CyclicalMultiShipActor(MultiShipActor):
    State = CyclicalMultiShipState


async def release_copy(supervisor: Supervisor, copy_id: str, allow_finish_task: bool, wait: bool = True) -> None:
    """
    Stop the copy of a removed ship: with `allow_finish_task`, a cyclical copy in the middle of its task finishes the
    task and ends there (`request_stop`); any other is cancelled (its own spawned actors too). Decided in one change
    of the copy's state, between two of its steps. Returns once it has stopped, or with `wait=False` and a task
    finishing, at once.
    """
    finishing = False

    def decide(state: BaseState) -> None:
        nonlocal finishing
        if state.finished:
            return
        if allow_finish_task and isinstance(state, CyclicalState) and state.in_task():
            request_stop(state)
            finishing = True
        else:
            cancel_tree(state)

    try:
        await supervisor.update(copy_id, decide)
    except KeyError:
        return  # no such row: nothing to stop
    if finishing and not wait:
        return
    await supervisor.wait(copy_id)  # until its task has ended and its lease is released
    if not finishing:
        await asyncio.gather(*(supervisor.cancel(child) for child in supervisor.store.children_of(copy_id)))


# --- the interface ---------------------------------------------------------------------------------------------------

def _ids(ships: str | Iterable[str]) -> list[str]:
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


def _drop(s: MultiShipState, ships: list[str], allow_finish_task: bool) -> list[str]:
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


def removal_order(s: MultiShipState) -> list[str]:
    """Which ships `remove_ship_count` takes first: idle ones (their copy has ended), then the others, most recently
    added first within each group."""
    newest_first = list(reversed(s.ships))
    return ([ship for ship in newest_first if ship in s.outcomes]
            + [ship for ship in newest_first if ship not in s.outcomes])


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
              ships: str | Iterable[str] = ()) -> str:
        """Start a pool running `template` once on each of `ships` (at least one) and on each ship added later.
        Returns its actor id."""
        return self._start(MultiShipState(template=template, prerequisites=prerequisites or ShipPrerequisites()),
                           ships, None)

    def start_cyclical(self, template: CyclicalState, prerequisites: ShipPrerequisites | None = None,
                       ships: str | Iterable[str] = (), inits: Mapping[str, BaseState] | None = None) -> str:
        """`start` for a cyclical template (a `CyclicalMultiShipState`): one cycle on each ship. `inits`: ship ->
        its own init actor (only for ships in `ships`)."""
        if not isinstance(template, CyclicalState):
            raise AllocationError(f"a cyclical multi-ship actor needs a cyclical template, not {template.kind!r}")
        state = CyclicalMultiShipState(template=template, prerequisites=prerequisites or ShipPrerequisites())
        return self._start(state, ships, inits)

    async def add_ships(self, actor_id: str, ships: str | Iterable[str],
                        inits: Mapping[str, BaseState] | None = None) -> list[str]:
        """Add ships to a running pool, which leases them at once and starts the template on each. `inits` (cyclical
        pools only): ship -> its own init actor, for ships among those added. Returns the ships."""
        ids = _ids(ships)
        _check_inits(ids, inits)

        def change(state: BaseState) -> None:
            s = _pool(state)
            if s.phase is PoolPhase.END:
                raise NotAPool(f"actor {s.actor_id} is ending: every copy has ended")
            if inits and not isinstance(s, CyclicalMultiShipState):
                raise AllocationError(f"inits need a cyclical multi-ship actor, not a {s.kind}")
            self._check_fleet(ids, s.prerequisites)
            held = sorted(set(ids) & set(s.ships))
            if held:
                raise ShipAlreadyHeld(f"already in pool {s.actor_id}: {held}")
            _lease(self._supervisor, s, s.tree_claims() | {ship_lease(ship) for ship in ids})
            s.ships += ids
            if inits:
                s.inits.update({ship: init.model_copy(deep=True) for ship, init in inits.items()})

        await self._update(actor_id, change)
        self._supervisor.nudge(actor_id)  # a pool waiting on its copies looks at its ships now
        return ids

    async def remove_ships(self, actor_id: str, ships: str | Iterable[str],
                           allow_finish_task: bool = False) -> list[str]:
        """Take the given ships out of a running pool and stop their copies (`allow_finish_task`: see the module).
        When it returns, nothing holds them."""
        ids = _ids(ships)

        def pick(s: MultiShipState) -> list[str]:
            missing = sorted(set(ids) - set(s.ships))
            if missing:
                raise ShipNotHeld(f"not in pool {s.actor_id}: {missing}")
            return ids

        return await self._remove(actor_id, pick, allow_finish_task)

    async def remove_ship_count(self, actor_id: str, count: int, allow_finish_task: bool = False) -> list[str]:
        """Take `count` ships out of a running pool (see `removal_order`) and stop their copies. Returns their ids;
        when it returns, nothing holds them."""
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise AllocationError(f"count must be a non-negative integer, not {count!r}")

        def pick(s: MultiShipState) -> list[str]:
            if count > len(s.ships):
                raise NotEnoughShips(f"pool {s.actor_id} holds {len(s.ships)} ship(s), cannot remove {count}")
            return removal_order(s)[:count]

        return await self._remove(actor_id, pick, allow_finish_task)

    def ships(self, actor_id: str) -> list[str]:
        """The ships of a pool, in the order added."""
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAPool(f"no actor {actor_id}")
        return list(_pool(state).ships)

    # --- internals -----------------------------------------------------------------------------------------------

    def _start(self, state: MultiShipState, ships: str | Iterable[str], inits: Mapping[str, BaseState] | None) -> str:
        template = state.template
        if "ship" not in type(template).model_fields:
            raise AllocationError(f"template {template.kind} has no `ship` field")
        _check_actor(template)
        ids = _ids(ships)
        if not ids:
            raise AllocationError("a multi-ship actor needs at least one ship (it ends once every copy has ended)")
        _check_inits(ids, inits)
        self._check_fleet(ids, state.prerequisites)
        state.ships = ids
        if inits:
            state.inits = {ship: init.model_copy(deep=True) for ship, init in inits.items()}
        try:
            self._supervisor.add(state)
        except LeaseConflict as error:
            raise ShipLeased(str(error)) from error
        return state.actor_id

    def _check_fleet(self, ids: list[str], prerequisites: ShipPrerequisites) -> None:
        fleet = self._fleet()
        unknown = [ship for ship in ids if ship not in fleet]
        if unknown:
            raise UnknownShip(f"no such ship(s): {unknown}")
        unfit = {ship: problems for ship in ids if (problems := prerequisites.problems(fleet[ship]))}
        if unfit:
            raise PrerequisitesNotMet("; ".join(f"{ship}: {', '.join(p)}" for ship, p in unfit.items()))

    async def _remove(self, actor_id: str, pick: Callable[[MultiShipState], list[str]],
                      allow_finish_task: bool) -> list[str]:
        removed: list[str] = []
        copies: list[str] = []

        def change(state: BaseState) -> None:
            s = _pool(state)
            if allow_finish_task and not isinstance(s, CyclicalMultiShipState):
                raise AllocationError(f"allow_finish_task needs a cyclical multi-ship actor, not a {s.kind}")
            ships = pick(s)
            copies[:] = _drop(s, ships, allow_finish_task)
            removed[:] = ships
            _lease(self._supervisor, s, s.tree_claims())  # shrinks: never conflicts

        await self._update(actor_id, change)
        await asyncio.gather(*(release_copy(self._supervisor, copy, allow_finish_task) for copy in copies))
        return removed

    async def _update(self, actor_id: str, change: Callable[[BaseState], None]) -> None:
        # Only running pools: the change edits the live lease table, which a stored actor without a task is not in.
        if not self._supervisor.is_running(actor_id):
            state = self._supervisor.get(actor_id)
            raise NotAPool(f"actor {actor_id} is not running" if state is not None else f"no actor {actor_id}")
        await self._supervisor.update(actor_id, change)
