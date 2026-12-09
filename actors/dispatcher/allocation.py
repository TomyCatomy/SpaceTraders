"""Manual allocation of ships to pools: StartPool, AddShips, RemoveShips, MoveShips (actors/multi_ship)."""
import asyncio
import logging

from actors.dispatcher.holds import _Holds
from actors.multi_ship import (
    AllocationError,
    MultiShipControl,
    MultiShipState,
    NotAPool,
    NotEnoughShips,
    PrerequisitesNotMet,
    ShipNotHeld,
    ShipPrerequisites,
    removal_order,
)
from runtime.control import AddShips, MoveShips, RemoveShips, StartPool
from runtime.events import EventType
from runtime.leases import ship_lease
from runtime.parts import load_state

log = logging.getLogger(__name__)


class _Allocation(_Holds):
    """Dispatcher layer: the pool commands, over `MultiShipControl` with the dispatcher's last scan as the fleet.
    Ships taken out of a pool are held while they are moved, so the dispatcher never assigns them in between."""
    _moves: set[asyncio.Task]

    def _pool_control(self, fleet=None) -> MultiShipControl:
        """Over the dispatcher's last scan, or the given `fleet` function."""
        return MultiShipControl(self._supervisor, fleet or (lambda: self._dispatcher_state().ships))

    async def _start_pool(self, command: StartPool):
        template = load_state(command.template)
        prerequisites = ShipPrerequisites.model_validate(command.prerequisites)
        inits = _inits(command.inits)
        if inits and not command.cyclical:
            raise AllocationError("inits need a cyclical pool (cyclical: true)")
        control = self._pool_control()
        actor_id = (control.start_cyclical(template, prerequisites, command.ships, inits) if command.cyclical
                    else control.start(template, prerequisites, command.ships))
        await self._release(command.ships)
        return self._done(command.ships, actor_id, self._supervisor.get(actor_id))

    async def _add_ships(self, command: AddShips):
        await self._pool_control().add_ships(command.actor_id, command.ships, _inits(command.inits) or None)
        await self._release(command.ships)
        return self._done(command.ships, command.actor_id, self._supervisor.get(command.actor_id))

    async def _remove_ships(self, command: RemoveShips):
        ships = self._pick(command.actor_id, command.ships, command.count)
        await self._remove_held(command.actor_id, ships, command.allow_finish_task, command.hold)
        return self._done(ships, command.actor_id, self._supervisor.get(command.actor_id), self._finishing(ships))

    async def _remove_held(self, actor_id: str, ships: list[str], allow_finish_task: bool, hold: bool = True,
                           lend: bool = False) -> None:
        """Hold `ships`, then take them out of the pool without waiting for tasks (`lend`: as lent out); a refused
        removal lifts the hold."""
        held = await self._hold(ships) if hold else []
        try:
            await self._pool_control().remove_ships(actor_id, ships, allow_finish_task, wait=False, lend=lend)
        except AllocationError:
            await self._release(held)
            raise

    async def _move_ships(self, command: MoveShips):
        """Hold, remove, add to the target, lift the hold. Ships finishing a task (`allow_finish_task`) are removed at
        once but added in the background when their copy ends. If the removal fails the hold is undone; if the add
        fails the ships stay held, out of both pools."""
        ships = self._pick(command.from_actor_id, command.ships, command.count)
        self._check_target(command.to_actor_id, ships)
        copies = [c for ship, c in self._running_pool(command.from_actor_id).running.items() if ship in ships]
        await self._remove_held(command.from_actor_id, ships, command.allow_finish_task)
        finishing = self._finishing(ships)
        if finishing:
            self._in_background(self._complete_move(command, ships, copies))
            return self._done(ships, command.to_actor_id, finishing=finishing)
        await self._add_moved(command, ships)
        return self._done(ships, command.to_actor_id, self._supervisor.get(command.to_actor_id))

    def _in_background(self, coroutine) -> None:
        task = asyncio.create_task(coroutine)
        self._moves.add(task)
        task.add_done_callback(self._moves.discard)

    async def _add_moved(self, command: MoveShips, ships: list[str]) -> None:
        await self._pool_control().add_ships(command.to_actor_id, ships, _inits(command.inits) or None)
        await self._release(ships)

    async def _complete_move(self, command: MoveShips, ships: list[str], copies: list[str]) -> None:
        """Wait for the removed ships' copies to end, then add the ships; reported as an event either way."""
        detail = {"ships": ships, "from": command.from_actor_id, "to": command.to_actor_id}
        try:
            await asyncio.gather(*(self._supervisor.wait(copy) for copy in copies), return_exceptions=True)
            await self._add_moved(command, ships)
        except Exception as error:  # noqa: BLE001 - reported as an event; the ships stay held
            log.warning("move_ships %s failed: %s", detail, error)
            self._supervisor.emit(EventType.ALLOCATION_FAILED, self._dispatcher_state(),
                                  detail={**detail, "error": f"{type(error).__name__}: {error}"})
            return
        self._supervisor.emit(EventType.SHIPS_MOVED, self._dispatcher_state(), detail=detail)

    def _pick(self, actor_id: str, ships: list[str] | None, count: int | None) -> list[str]:
        """The ships a remove or move is about: `ships` (each in the pool), or `count` of them in removal order."""
        pool = self._running_pool(actor_id)
        if ships is None:
            if count > len(pool.ships):
                raise NotEnoughShips(f"pool {actor_id} holds {len(pool.ships)} ship(s), cannot remove {count}")
            return removal_order(pool)[:count]
        missing = sorted(set(ships) - set(pool.ships))
        if missing:
            raise ShipNotHeld(f"not in pool {actor_id}: {missing}")
        return list(ships)

    def _check_target(self, actor_id: str, ships: list[str]) -> None:
        """What add_ships will check, checked before anything is removed: a running pool the ships qualify for."""
        pool = self._running_pool(actor_id)
        fleet = self._known(ships)
        unfit = {ship: problems for ship in ships if (problems := pool.prerequisites.problems(fleet[ship]))}
        if unfit:
            raise PrerequisitesNotMet("; ".join(f"{ship}: {', '.join(p)}" for ship, p in unfit.items()))

    def _running_pool(self, actor_id: str) -> MultiShipState:
        state = self._supervisor.get(actor_id)
        if not isinstance(state, MultiShipState) or state.finished or not self._supervisor.is_running(actor_id):
            raise NotAPool(f"actor {actor_id} is not a running multi-ship actor")
        return state

    def _finishing(self, ships: list[str]) -> list[str]:
        """Removed ships still leased: their copy is finishing its task."""
        leases = self._supervisor.leases.snapshot()
        return [ship for ship in ships if leases.get(ship_lease(ship))]


def _inits(inits: dict[str, dict]) -> dict:
    return {ship: load_state(init) for ship, init in inits.items()}
