"""Recovering pending starts after a restart: orders lost to a crash are placed again, hopeless ones end `failed`."""
import asyncio

from actors.dispatcher.start_buy import _Buying
from actors.operations import Buy, OperationStatus
from actors.operations.pending import stored_detail
from runtime.control import CommandResult


class _StartRecovery(_Buying):
    """Dispatcher layer: `_recover_starts` (at start) over the pending starts and queued orders."""

    @property
    def _starts_lock(self) -> asyncio.Lock:
        """Held while a pending start is recorded and ordered, and while a restart recovers them: the recovery never
        sees a start whose orders are still being placed."""
        return self.__dict__.setdefault("_starts_lock_", asyncio.Lock())

    async def _recover_starts(self) -> None:
        async with self._starts_lock:
            await self._recover_starts_locked()

    async def _recover_starts_locked(self) -> None:
        """At start: a pending start that lost its first order to a crash (the record exists, no order was placed or
        recorded or runs: adopted first) places it again. Queued orders go on (the next is placed unless one runs: its
        id is stored before placing, so none is doubled or skipped). One with every order placed, none live, none
        queued and no handover in flight never gets a ship: it ends `failed`."""
        for operation_id, pending in list(self._dispatcher_state().starts.items()):
            if self._supervisor.get(operation_id) is not None or self._handing_to(operation_id):
                continue
            have = {*pending.orders, *self._orders_for(operation_id)}
            live = any((o := self._supervisor.get(a)) is not None and not o.finished for a in have)
            buys = [Buy(b["role"], stored_detail(b["detail"])) for b in pending.buys]
            if unrecorded := [o for o in have if o not in pending.orders]:  # placed, the crash cut recording short
                await self._orders_recorded(operation_id, unrecorded)
            if not have and buys:
                ordered = await self._order_buys(operation_id, buys, queued=True)
                if isinstance(ordered, CommandResult):
                    await self._drop_pending(operation_id, ordered.error or "its ships could not be ordered",
                                             OperationStatus.FAILED)
                else:
                    await self._orders_recorded(operation_id, ordered)
            elif not live and operation_id not in self._dispatcher_state().order_queues:
                await self._drop_pending(operation_id, "its ships were not bought (no order is running)",
                                         OperationStatus.FAILED)
        for operation_id in list(self._dispatcher_state().order_queues):
            async with self._queue_lock:
                await self._place_next(operation_id)
