"""Giving lent pool ships back: when the borrower ends, at start, and for ships a crash left on loan."""
import asyncio
import logging

from actors.dispatcher.policy import DispatcherState
from actors.dispatcher.waiting import _Waiting
from actors.multi_ship import AllocationError, MultiShipControl, MultiShipState
from runtime.leases import ship_lease
from runtime.state import BaseState

log = logging.getLogger(__name__)


class _GivingBack(_Waiting):
    """Dispatcher layer: loans end. When the borrower ends each ship rejoins its pool, which starts a copy on it as on
    any added ship; if it cannot rejoin, the pool stops waiting for it (`unlend`) and it is released. At start, loans
    whose borrower ended are given back and pools stop waiting for ships no loan holds. Needs `_lend_lock`,
    `_loans_deferred`, `_serve_waiting` (the layer above)."""
    _lend_lock: asyncio.Lock

    def _on_borrower_finished(self, state: BaseState) -> None:
        if any(loan.borrower == state.actor_id for loan in self._dispatcher_state().loans.values()):
            self._in_background(self._give_back_all(state.actor_id))

    async def _give_back_all(self, borrower: str) -> None:
        async with self._lend_lock:
            for ship, loan in list(self._dispatcher_state().loans.items()):
                if loan.borrower == borrower:
                    await self._give_back(ship)

    async def _give_back(self, ship: str) -> None:
        """Back into its pool if that still runs (which lifts the hold), else just released to the dispatcher."""
        loan = self._dispatcher_state().loans.get(ship)
        pool = self._supervisor.get(loan.pool) if loan else None
        if self._not_running_yet(loan.pool if loan else None):
            self._loans_deferred = True  # stored but not resumed yet: the ship stays on loan until the pool runs
            return
        if isinstance(pool, MultiShipState) and not pool.finished and ship not in pool.ships:
            try:
                await self._members_control().add(pool.actor_id, None, [ship])
            except AllocationError as error:
                log.info("cannot give %s back to pool %s: %s", ship, pool.actor_id, error)
                await self._unlend(pool.actor_id, [ship])
        await self._release([ship])
        await self._change_loans(lambda loans: loans.pop(ship, None))

    async def _unlend(self, pool: str, ships: list[str]) -> None:
        try:
            await MultiShipControl(self._supervisor, lambda: self._dispatcher_state().ships).unlend(pool, ships)
        except AllocationError as error:  # the pool has ended meanwhile: nothing waits
            log.info("pool %s: cannot stop waiting for %s: %s", pool, ships, error)

    async def _settle_loans(self) -> None:
        """At start: give back what ended borrowers held, forget stale `lent` ships, serve waiting asks."""
        holders = self._supervisor.leases.snapshot()
        async with self._lend_lock:
            for ship, loan in list(self._dispatcher_state().loans.items()):
                if loan.borrower not in holders.get(ship_lease(ship), []):
                    await self._give_back(ship)
            await self._forget_stale_lent()
        await self._serve_waiting()

    async def _forget_stale_lent(self) -> None:
        """Pools waiting for lent ships that no loan holds (a crash between giving back and recording it)."""
        loans = self._dispatcher_state().loans
        for pool in [s for s in self._supervisor.running() if isinstance(s, MultiShipState) and not s.finished]:
            stale = [ship for ship in pool.lent if ship not in loans or loans[ship].pool != pool.actor_id]
            if stale:
                await self._unlend(pool.actor_id, stale)

    async def _change_loans(self, change) -> None:
        def apply(state: BaseState) -> None:
            if isinstance(state, DispatcherState):
                change(state.loans)
        await self._supervisor.update(self.actor_id, apply)
