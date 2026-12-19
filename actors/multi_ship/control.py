"""MultiShipControl: start pools and move ships in and out of them."""
from collections.abc import Callable, Iterable, Mapping

from actors.cyclical import CyclicalState
from actors.jobs import ShipInfo
from actors.members import MembersControl
from actors.multi_ship.changes import _Unlend
from actors.multi_ship.checks import _check_fleet, _check_start, _ids, _pool
from actors.multi_ship.errors import AllocationError, NotAPool, ShipLeased
from actors.multi_ship.state import CyclicalMultiShipState, MultiShipState, ShipPrerequisites
from runtime.leases import LeaseConflict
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
        self._running_pool(actor_id)
        return await self._members().add(actor_id, None, ships, inits=inits)

    async def remove_ships(self, actor_id: str, ships: str | Iterable[str],
                           allow_finish_task: bool = False, wait: bool = True, lend: bool = False) -> list[str]:
        """Take the given ships out of a running pool and stop their copies (`allow_finish_task`: see the module).
        When it returns, nothing holds them; except with `wait=False`, which does not wait for copies finishing
        their task (cancelled copies are still waited for: one step). With `lend` the ships are lent out: the pool
        keeps them in `lent` and does not end until `add_ships` gives them back or `unlend` gives them up."""
        self._running_pool(actor_id)
        removal = await self._members().remove(actor_id, ships=_ids(ships), finish_task=allow_finish_task, wait=wait,
                                               lend=lend)
        return removal.removed

    async def unlend(self, actor_id: str, ships: str | Iterable[str]) -> None:
        """Give up waiting for lent ships (they will not come back); a pool with nothing else to wait for ends."""
        await self._update(actor_id, _Unlend(_ids(ships)))
        self._supervisor.nudge(actor_id)

    async def remove_ship_count(self, actor_id: str, count: int, allow_finish_task: bool = False,
                                wait: bool = True) -> list[str]:
        """Take `count` ships out of a running pool (see `removal_order`) and stop their copies. Returns their ids;
        when it returns, nothing holds them (`wait`: as for `remove_ships`)."""
        self._running_pool(actor_id)
        removal = await self._members().remove(actor_id, count=count, finish_task=allow_finish_task, wait=wait)
        return removal.removed

    def ships(self, actor_id: str) -> list[str]:
        """The ships of a pool, in the order added."""
        state = self._supervisor.get(actor_id)
        if state is None:
            raise NotAPool(f"no actor {actor_id}")
        return list(_pool(state).ships)

    def _members(self) -> MembersControl:
        return MembersControl(self._supervisor, self._fleet)

    def _running_pool(self, actor_id: str) -> MultiShipState:
        """The running pool `actor_id`, else NotAPool."""
        state = self._supervisor.get(actor_id)
        if state is None or state.finished or not self._supervisor.is_running(actor_id):
            raise NotAPool(f"no running actor {actor_id}" if state is None else f"actor {actor_id} is not running")
        return _pool(state)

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

    async def _update(self, actor_id: str, change: Callable[[BaseState], None]) -> None:
        # Only running pools: the change edits the live lease table, which a stored actor without a task is not in.
        if not self._supervisor.is_running(actor_id):
            state = self._supervisor.get(actor_id)
            raise NotAPool(f"actor {actor_id} is not running" if state is not None else f"no actor {actor_id}")
        await self._supervisor.update(actor_id, change)
