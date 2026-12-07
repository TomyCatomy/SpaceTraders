"""MultiShipControl: start pools and move ships in and out of them."""
import asyncio
from collections.abc import Callable, Iterable, Mapping

from actors.cyclical import CyclicalState
from actors.jobs import ShipInfo
from actors.multi_ship.actor import release_copy
from actors.multi_ship.checks import _check_fleet, _check_inits, _check_start, _drop, _ids, _lease, _pool, removal_order
from actors.multi_ship.errors import (
    AllocationError,
    NotAPool,
    NotEnoughShips,
    ShipAlreadyHeld,
    ShipLeased,
    ShipNotHeld,
)
from actors.multi_ship.state import CyclicalMultiShipState, MultiShipState, PoolPhase, ShipPrerequisites
from runtime.leases import LeaseConflict, ship_lease
from runtime.state import BaseState
from runtime.supervisor import Supervisor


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
            _check_fleet(self._fleet(), ids, s.prerequisites)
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

    def _start(self, state: MultiShipState, ships: str | Iterable[str], inits: Mapping[str, BaseState] | None) -> str:
        ids = _check_start(state, ships, inits)
        _check_fleet(self._fleet(), ids, state.prerequisites)
        state.ships = ids
        if inits:
            state.inits = {ship: init.model_copy(deep=True) for ship, init in inits.items()}
        try:
            self._supervisor.add(state)
        except LeaseConflict as error:
            raise ShipLeased(str(error)) from error
        return state.actor_id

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
