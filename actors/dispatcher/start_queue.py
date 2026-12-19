"""The ship orders of an operation's buy entries, placed one after another (one BuyShips order runs at a time)."""
import asyncio
from uuid import uuid4

from actors.buy_ships import BuyShipsState
from actors.dispatcher.orders import _Orders
from actors.dispatcher.policy import DispatcherState
from actors.dispatcher.receivers import then_entries
from actors.operations import Buy, QueuedOrder, order_groups
from runtime.control import BuyDetail, BuyShipsOrder, CommandResult, ErrorKind
from runtime.state import HandActor, Status


def _dump(buy: Buy) -> dict:
    return {"role": buy.role, "detail": buy.detail.model_dump(mode="json")}


def _load(entry: dict) -> Buy:
    return Buy(entry["role"], BuyDetail.model_validate(entry["detail"]))


def _command(operation_id: str, queued: QueuedOrder) -> BuyShipsOrder:
    """The order for one group: each ship handed to its own entry's role, site and mode."""
    group = [_load(e) for e in queued.buys]
    detail = group[0].detail
    then = [HandActor(actor=operation_id, role=b.role, site=b.detail.site, mode=b.detail.mode)
            for b in group for _ in range(b.detail.count)]
    return BuyShipsOrder(
        ship_type=detail.type, count=len(then), shipyard=detail.shipyard, system=detail.system,
        delivery=detail.delivery, deliver_to=detail.deliver_to, time_value=detail.time_value,
        credit_reserve=detail.credit_reserve, max_price=detail.max_price, then=then[0] if len(then) == 1 else then)


class _OrderQueue(_Orders):
    """Dispatcher layer: `_order_buys` places an operation's first ship order and queues the others (dispatcher
    state); `_place_next` places the next one once none runs for it (when an order ends, and after a restart). The
    queued order's actor id is chosen and stored before it is placed: placing it again after a crash finds it."""

    @property
    def _queue_lock(self) -> asyncio.Lock:
        return self.__dict__.setdefault("_queue_lock_", asyncio.Lock())

    async def _order_buys(self, operation_id: str, buys: list[Buy], queued: bool = False) -> list[str] | CommandResult:
        """Place the first group's ship order (with `then` = the operation) and queue the other groups' behind it
        (`queued`: they already are, with the pending start's record); the order's id (a list), or its refusal."""
        groups = order_groups(buys)
        if not groups:
            return []
        if len(groups) > 1 and not queued:
            rest = [QueuedOrder(buys=[_dump(b) for b in group]) for group in groups[1:]]
            await self._change_dispatcher(lambda d: d.order_queues.setdefault(operation_id, []).extend(rest))
        result = await self._order(_command(operation_id, QueuedOrder(buys=[_dump(b) for b in groups[0]])))
        if not result.ok:
            await self._drop_queue(operation_id)
            return result
        return [result.actor_id]

    async def _advance_all(self) -> None:
        async with self._queue_lock:
            for operation_id in list(self._dispatcher_state().order_queues):
                await self._place_next(operation_id)

    async def _place_next(self, operation_id: str) -> list[str] | CommandResult:
        """Place the head of the queue if no order of the operation runs; [] when it waits. Needs `_queue_lock`."""
        d = self._dispatcher_state()
        if not d.order_queues.get(operation_id):
            return []
        if not self._operation_waiting(operation_id):
            await self._drop_queue(operation_id)  # the operation ended: nothing more to buy for it
            return []
        head = d.order_queues[operation_id][0]
        if head.order_id is None:
            if self._orders_for(operation_id):
                return []
            order_id = uuid4().hex
            await self._change_dispatcher(lambda s: setattr(s.order_queues[operation_id][0], "order_id", order_id))
            head = self._dispatcher_state().order_queues[operation_id][0]
        if self._supervisor.get(head.order_id) is None:
            result = await self._order(_command(operation_id, head), actor_id=head.order_id)
            if not result.ok:
                if result.error_kind is ErrorKind.CONFLICT:
                    return []  # another order holds the lease: tried again when one ends
                await self._drop_queue(operation_id)
                return result
        await self._change_dispatcher(lambda s: _placed(s, operation_id, head.order_id))
        return [head.order_id]

    def _operation_waiting(self, operation_id: str) -> bool:
        """Whether the operation still runs or waits for its first ship (else nothing is bought for it)."""
        d = self._dispatcher_state()
        record = d.operations.get(operation_id)
        if record is not None and record.finished:
            return False
        return operation_id in d.starts or self._supervisor.get(operation_id) is not None or record is None

    async def _drop_queue(self, operation_id: str) -> None:
        if operation_id in self._dispatcher_state().order_queues:
            await self._change_dispatcher(lambda d: d.order_queues.pop(operation_id, None))

    async def _order_ended(self, state: BuyShipsState) -> None:
        """A ship order ended: when it did not complete its operations buy no more; then the next orders go."""
        async with self._queue_lock:
            if state.status is not Status.DONE:
                for then in then_entries(state.then):
                    await self._drop_queue(getattr(then, "actor", None))
            for operation_id in list(self._dispatcher_state().order_queues):
                await self._place_next(operation_id)


def _placed(d: DispatcherState, operation_id: str, order_id: str) -> None:
    d.order_queues[operation_id].pop(0)
    if not d.order_queues[operation_id]:
        del d.order_queues[operation_id]
    if order_id not in d.operation_orders.get(operation_id, []):
        d.operation_orders[operation_id] = [*d.operation_orders.get(operation_id, []), order_id]
    if operation_id in d.starts and order_id not in d.starts[operation_id].orders:
        d.starts[operation_id].orders.append(order_id)
