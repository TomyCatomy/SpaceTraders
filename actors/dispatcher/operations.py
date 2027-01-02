"""Operation views: the records in `DispatcherState.operations`, read live from the actors."""
from collections.abc import Callable
from datetime import datetime
from typing import Any

from actors.buy_ships.summary import order_summary
from actors.dispatcher.policy import DispatcherState
from actors.extraction import ExtractionState, extraction_view
from actors.operations import (
    OPERATION_KINDS,
    Operation,
    detail,
    is_operation,
    item,
    needs,
    note,
    prune_records,
    refresh,
)
from runtime.state import BaseState
from runtime.supervisor import Supervisor

ENDED_KEPT = 200  # finished actors remembered until a scan records them


class _OperationViews:
    """
    Dispatcher layer: `operations()`, `operation(id)`, `operation_kinds()` (DispatcherControl). The records are kept by
    the dispatcher's steps (actors/dispatcher/actor.py: the backfill, then every scan) and by `assign_job`, never by
    a command on its actor, which would wake it; a read brings a copy of them up to date with the actors instead, so
    it is complete the moment an actor starts or ends. Needs `_supervisor`, `actor_id`.
    """
    _supervisor: Supervisor
    actor_id: str | None
    _dispatcher_state: Callable[[], DispatcherState]
    _target_view: Callable[[str], dict[str, Any] | None]

    def _init_operations(self) -> None:
        self._ended: dict[str, tuple[BaseState, datetime]] = {}  # oldest first

    def _note_ended(self, state: BaseState) -> None:
        """A top-level actor finished: remembered (in memory) so a read sees it before the next scan records it."""
        self._ended[state.actor_id] = (state, self._supervisor.ctx.clock.now())
        while len(self._ended) > ENDED_KEPT:
            del self._ended[next(iter(self._ended))]

    def operations(self, finished: bool = False, internal: bool = False) -> list[dict[str, Any]]:
        """Running operations (paused and waiting ones too), with `finished` the finished ones as well, oldest first;
        `internal` adds the actors that are no operator kind (a travel, a fetch)."""
        records = self._records()
        return [{**item(r, None if r.finished else self._supervisor.get(r.id)), "target": self._target_view(r.id)}
                for r in records if (finished or not r.finished) and (internal or not r.internal)]

    def operation(self, operation_id: str) -> dict[str, Any] | None:
        record = self._records_by_id().get(operation_id)
        if record is None:
            return None
        loans = [{"ship": ship, "pool": loan.pool, "borrower": loan.borrower}
                 for ship, loan in self._dispatcher_state().loans.items() if operation_id in (loan.pool, loan.borrower)]
        children = [{"id": s.actor_id, "kind": s.kind, "status": s.status.value}
                    for s in self._supervisor.running() if s.parent_id == operation_id]
        state = None if record.finished else self._supervisor.get(operation_id)
        return {**detail(record, state, loans, children), "target": self._target_view(operation_id),
                "orders": self._order_summaries(record)}

    def _order_summaries(self, record: Operation) -> list[dict[str, Any]]:
        """The ship orders that buy for the operation, finished ones too: the shipyard chosen per type and every
        ship bought with the price paid (the record's, brought up to date with the orders still known)."""
        seen = {o["id"]: o for o in record.orders}
        for order_id in self._dispatcher_state().operation_orders.get(record.id, []):
            if (state := self._supervisor.get(order_id)) is not None:
                seen[order_id] = order_summary(order_id, state)
        return list(seen.values())

    def operation_sites(self, operation_id: str) -> list[dict[str, Any]] | None:
        """The sites of a running extraction as its own view shows them; None for an operation without sites."""
        state = self._supervisor.get(operation_id)
        return extraction_view(state)["sites"] if isinstance(state, ExtractionState) else None

    def operation_kinds(self, internal: bool = False) -> list[dict[str, Any]]:
        """The kinds with their schema, roles, limits, and what each needs from the cache now (`needs`)."""
        reader = getattr(self._supervisor.ctx.cache, "reader", None)
        return [{**k.view(), "needs": [n.view() for n in needs(k.name, reader)]}
                for k in OPERATION_KINDS.values() if internal or not k.internal]

    def _records_by_id(self) -> dict:
        records = dict(self._dispatcher_state().operations)
        now = self._supervisor.ctx.clock.now()
        refresh(records, self._supervisor.running(), self._supervisor.get, now)
        # copied first: sync HQ routes read from a worker thread while the loop notes actors that end
        for state, at in self._ended.copy().values():
            if is_operation(state) and state.actor_id not in records:
                note(records, state, now, adopted=True, at=at, prune=False)
        prune_records(records)  # once: after each note it sorted the whole history again
        return records

    def _records(self) -> list:
        return sorted(self._records_by_id().values(), key=lambda r: (r.started_at is None, r.started_at, r.id))
