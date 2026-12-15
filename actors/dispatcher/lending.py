"""Lending pool ships to actors that ask to borrow some (`BaseState.ship_request`), and giving them back."""
import asyncio
import logging

from actors.dispatcher.policy import DispatcherState, Loan
from actors.dispatcher.waiting import _Waiting
from actors.multi_ship import AllocationError, MultiShipState
from runtime.events import EventFilter, EventType
from runtime.leases import ship_lease
from runtime.state import BaseState, ShipRequest

log = logging.getLogger(__name__)


class _Lending(_Waiting):
    """Dispatcher layer: whenever a running top-level actor asks for ships after a step, it lends idle pool ships (their
    copy ended, or waits for its rerun) and ships whose copy is `lendable()` (e.g. a trade round with nothing aboard),
    never a pool's last running copy. A loan is recorded on the dispatcher's state first, then the ship is lent out of
    its pool (held, its copy cancelled, kept in the pool's `lent`, so the pool does not end while it is away) and
    offered (`offer_ships`); the borrower leases it in its next step. When the borrower ends, the ship rejoins its
    pool, which starts a copy on it as on any added ship; if it cannot rejoin, the pool stops waiting for it
    (`unlend`) and it is released. At start, loans whose borrower ended are given back, pools stop waiting for ships
    no loan holds, and waiting requests are served."""

    def _init_lending(self) -> None:
        self._lend_lock = asyncio.Lock()
        self._loan_server: asyncio.Task | None = None

    def _start_lending(self) -> None:
        types = frozenset({EventType.STEP.value, EventType.STARTED.value})  # started: waiting ships may go
        subscription = self._supervisor.events.subscribe(EventFilter(types=types))
        self._loan_server = asyncio.create_task(self._serve_loans(subscription))
        self._in_background(self._settle_loans())

    async def _serve_loans(self, subscription) -> None:
        async for event in subscription:
            try:
                state = self._supervisor.get(event.actor_id) if event.actor_id else None
                if event.type is EventType.STARTED:
                    await self._retry_deferred()
                elif event.type is EventType.LAGGED:
                    await self._serve_waiting()
                elif state is not None and _serves(state):
                    await self._serve(state)
            except Exception:  # noqa: BLE001 - a failed loan must not stop lending
                log.exception("lending after %s failed", event.type)

    async def _retry_deferred(self) -> None:
        """An actor started: give back the ships that waited for their pool to run (later layers add to it)."""
        if self._loans_deferred:
            self._loans_deferred = False
            await self._settle_loans()

    async def _serve_waiting(self) -> None:
        for state in self._supervisor.running():
            if _serves(state):
                await self._serve(state)

    async def _serve(self, state: BaseState) -> None:
        """What a top-level actor asks of the dispatcher after a step (later layers add to it)."""
        if state.ship_request() is not None:
            await self._lend(state.actor_id)

    async def _lend(self, borrower: str) -> None:
        async with self._lend_lock:
            live = self._supervisor.get(borrower)
            request = None if live is None or live.finished else live.ship_request()
            picks = self._lendable(request)[:request.count] if request else []
            if not picks:
                return
            await self._change_loans(lambda loans: loans.update({s: Loan(pool=p, borrower=borrower) for p, s in picks}))
            lent = [ship for pool, ship in picks if await self._take_out(pool, ship)]
            taken: list[str] = []
            await self._supervisor.update(borrower, lambda state: taken.extend(state.offer_ships(lent)))
            self._supervisor.nudge(borrower)
            for ship in [ship for _, ship in picks if ship not in taken]:
                await self._give_back(ship)

    def _lendable(self, request: ShipRequest) -> list[tuple[str, str]]:
        """(pool, ship) pairs that may be lent for `request`, idle ships first."""
        fleet, loans = self._dispatcher_state().ships, self._dispatcher_state().loans
        idle, busy = [], []
        for pool in self._supervisor.running():
            if not isinstance(pool, MultiShipState) or pool.finished or pool.paused:
                continue
            fits = [s for s in pool.ships if s not in loans and s in fleet and _fits(fleet[s], request)]
            idle += [(pool.actor_id, s) for s in fits if s not in pool.running]
            spare = len(pool.running) - 1  # keep one copy running: the pool goes on working
            busy += [(pool.actor_id, s) for s in fits if s in pool.running and self._copy_lendable(pool, s)][:spare]
        return idle + busy

    def _copy_lendable(self, pool: MultiShipState, ship: str) -> bool:
        copy = self._supervisor.get(pool.running[ship])
        return copy is not None and not copy.finished and copy.lendable()

    async def _take_out(self, pool: str, ship: str) -> bool:
        try:
            await self._remove_held(pool, [ship], allow_finish_task=False, lend=True)
            return True
        except AllocationError as error:
            log.info("cannot lend %s from pool %s: %s", ship, pool, error)
            return False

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
                await self._pool_control().add_ships(pool.actor_id, [ship])
            except AllocationError as error:
                log.info("cannot give %s back to pool %s: %s", ship, pool.actor_id, error)
                await self._unlend(pool.actor_id, [ship])
        await self._release([ship])
        await self._change_loans(lambda loans: loans.pop(ship, None))

    async def _unlend(self, pool: str, ships: list[str]) -> None:
        try:
            await self._pool_control().unlend(pool, ships)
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


def _fits(ship, request: ShipRequest) -> bool:
    return ship.cargo_capacity >= request.min_cargo and (request.system is None or ship.system == request.system)


def _serves(state: BaseState) -> bool:
    """Whether the dispatcher serves this actor after a step: every top-level one, and a spawned one that holds
    ships only to have them handed over (a BuyShips an Explore started)."""
    return state.parent_id is None or bool(state.ship_handovers())
