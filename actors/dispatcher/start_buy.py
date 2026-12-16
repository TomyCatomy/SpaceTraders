"""The buy entries of `StartOperation`, and operations that exist before their first ship does (design 2.4)."""
import asyncio
from uuid import uuid4

from actors.buy_ships import BuyShipsState
from actors.dispatcher.orders import _Orders
from actors.dispatcher.policy import DispatcherState
from actors.dispatcher.receivers import then_entries
from actors.operations import (
    Buy,
    HistoryEntry,
    Operation,
    OperationStatus,
    Origin,
    Outcome,
    PendingStart,
    Plan,
    order_groups,
)
from runtime.control import BuyDetail, BuyShipsOrder, CommandResult
from runtime.state import BaseState, HandActor, Status


def _adopt(d: DispatcherState, order: str, operation_id: str) -> None:
    d.operation_orders[operation_id] = [*d.operation_orders.get(operation_id, []), order]
    if operation_id in d.starts and order not in d.starts[operation_id].orders:
        d.starts[operation_id].orders.append(order)


def _dump(buy: Buy) -> dict:
    return {"role": buy.role, "detail": buy.detail.model_dump(mode="json")}


def _adopt_all(d: DispatcherState, orders: list[str], operation_id: str) -> None:
    for order in orders:
        _adopt(d, order, operation_id)


class _Buying(_Orders):
    """Dispatcher layer: `_order_buys` (a ship order per buy entry, handing each ship to the operation), pending
    starts (`_new_pending`), and what stops or ends one."""

    async def _order_buys(self, operation_id: str, buys: list[Buy]) -> list[str] | CommandResult:
        """Start one order per entry with `then` = the operation; the orders' ids, or the first refusal (the orders
        started before it are cancelled)."""
        ids: list[str] = []
        for group in order_groups(buys):
            detail = group[0].detail
            then = [HandActor(actor=operation_id, role=b.role, site=b.detail.site, mode=b.detail.mode)
                    for b in group for _ in range(b.detail.count)]
            result = await self._order(BuyShipsOrder(
                ship_type=detail.type, count=len(then), shipyard=detail.shipyard, system=detail.system,
                delivery=detail.delivery, deliver_to=detail.deliver_to, time_value=detail.time_value,
                credit_reserve=detail.credit_reserve, max_price=detail.max_price,
                then=then[0] if len(then) == 1 else then))
            if not result.ok:
                await self._cancel_all(ids)
                return result
            ids.append(result.actor_id)
        return ids

    async def _cancel_all(self, actor_ids: list[str]) -> None:
        for actor_id in actor_ids:
            state = self._supervisor.get(actor_id)
            if state is not None and not state.finished:
                await self._supervisor.cancel(actor_id)

    async def _new_pending(self, plan: Plan, title: str | None, labels: list[str], system: str | None = None,
                           buys: list[Buy] = ()) -> str:
        """The record of an operation with no ship yet (status `starting`) and what builds it; returns its id."""
        operation_id, now = uuid4().hex, self._supervisor.ctx.clock.now()
        record = Operation(
            id=operation_id, kind=plan.kind.name, actor_kind=plan.kind.name,
            title=title or f"{plan.kind.name.replace('_', ' ').capitalize()} (waiting for its ships)",
            status=OperationStatus.STARTING, status_since=now, params=plan.params, origin=Origin(by="operator"),
            labels=labels, started_at=now, history=[HistoryEntry(at=now, event="started",
                                                                 status=OperationStatus.STARTING)])

        def record_it(d: DispatcherState) -> None:
            d.operations[operation_id] = record
            d.starts[operation_id] = PendingStart(kind=plan.kind.name, title=title, params=plan.params,
                                              system=system, buys=[_dump(b) for b in buys])
        await self._change_dispatcher(record_it)
        return operation_id

    async def _orders_recorded(self, operation_id: str, order_ids: list[str]) -> None:
        def record(d: DispatcherState) -> None:
            d.operation_orders[operation_id] = [*d.operation_orders.get(operation_id, []), *order_ids]
            if operation_id in d.starts:
                d.starts[operation_id].orders = list(order_ids)
        await self._change_dispatcher(record)

    async def _adopt_orders(self) -> None:
        """At start: ship orders running for an operation that does not list them (a crash between ordering and
        recording) are recorded, so a stop cancels them and a pending start learns when they all ended."""
        known = {o for orders in self._dispatcher_state().operation_orders.values() for o in orders}
        found = {o: op for op in self._operations_with_orders() for o in self._orders_for(op) if o not in known}
        if found:
            await self._change_dispatcher(lambda d: [_adopt(d, order, op) for order, op in found.items()])

    @property
    def _starts_lock(self) -> asyncio.Lock:
        """Held while a pending start is recorded and ordered, and while a restart recovers them: the recovery never
        sees a start whose orders are still being placed."""
        return self.__dict__.setdefault("_starts_lock_", asyncio.Lock())

    async def _recover_starts(self) -> None:
        async with self._starts_lock:
            await self._recover_starts_locked()

    async def _recover_starts_locked(self) -> None:
        """At start: a pending start that lost its orders to a crash (the record exists, the orders were not all
        placed) places the missing ones again, counting the orders it has (recorded or running, adopted first), so
        none is doubled. One with every order placed, none live and no handover in flight never gets a ship: it
        ends `failed`."""
        for operation_id, pending in list(self._dispatcher_state().starts.items()):
            if self._supervisor.get(operation_id) is not None or self._handing_to(operation_id):
                continue
            have = {*pending.orders, *self._orders_for(operation_id)}
            live = any((o := self._supervisor.get(a)) is not None and not o.finished for a in have)
            buys = [Buy(b["role"], BuyDetail.model_validate(b["detail"])) for b in pending.buys]
            missing = [b for group in order_groups(buys)[len(have):] for b in group]
            if missing:
                ordered = await self._order_buys(operation_id, missing)
                if isinstance(ordered, CommandResult):
                    await self._drop_pending(operation_id, ordered.error or "its ships could not be ordered",
                                             OperationStatus.FAILED)
                else:
                    await self._change_dispatcher(lambda d, ids=ordered: _adopt_all(d, ids, operation_id))
            elif not live:
                await self._drop_pending(operation_id, "its ships were not bought (no order is running)",
                                         OperationStatus.FAILED)

    def _operations_with_orders(self) -> set[str]:
        return {getattr(t, "actor", None) for s in self._supervisor.running() if isinstance(s, BuyShipsState)
                for t in then_entries(s.then)} - {None}

    async def _drop_pending(self, operation_id: str, why: str, status: OperationStatus) -> None:
        """The operation never got a ship: it ends (`stopped` by the operator, else `failed`), its record kept."""
        now = self._supervisor.ctx.clock.now()

        def end(d: DispatcherState) -> None:
            d.starts.pop(operation_id, None)
            record = d.operations.get(operation_id)
            if record is not None and not record.finished:
                entry = HistoryEntry(at=now, event="finished", status=status, note=why)
                d.operations[operation_id] = record.model_copy(update={
                    "status": status, "status_since": now, "finished_at": now, "outcome": Outcome(status=status,
                                                                                                    reason=why),
                    "history": [*record.history, entry]})
        await self._change_dispatcher(end)

    async def _stop_orders(self, operation_id: str) -> None:
        """Stopping an operation ends the orders still buying ships for it."""
        recorded = self._dispatcher_state().operation_orders.get(operation_id, [])
        await self._cancel_all([*recorded, *self._orders_for(operation_id)])

    def _orders_for(self, operation_id: str) -> list[str]:
        """Running ship orders handing their ships to `operation_id`, recorded or not (a crash may have left one
        unrecorded)."""
        return [s.actor_id for s in self._supervisor.running()
                if isinstance(s, BuyShipsState) and any(getattr(t, "actor", None) == operation_id
                                                        for t in then_entries(s.then))]

    def _expire_pending(self, state: BaseState) -> None:
        """A finished order: a pending start whose orders have all ended without handing it a ship never will run."""
        if state.status is Status.CANCELLED or state.actor_id == self.actor_id:
            return
        starts = self._dispatcher_state().starts
        for operation_id, pending in starts.items():
            if state.actor_id in pending.orders and self._supervisor.get(operation_id) is None:
                self._in_background(self._expire(operation_id, pending, state))

    async def _expire(self, operation_id: str, pending: PendingStart, last: BaseState) -> None:
        live = [o for o in pending.orders if o != last.actor_id and not (self._supervisor.get(o) or last).finished]
        if not live and operation_id in self._dispatcher_state().starts and not self._handing_to(operation_id):
            why = f"its ships were not bought ({last.last_error or last.status.value})"
            await self._drop_pending(operation_id, why, OperationStatus.FAILED)

    def _handing_to(self, operation_id: str) -> bool:
        return any(getattr(r.then, "actor", None) == operation_id for r in self._dispatcher_state().handovers.values())
