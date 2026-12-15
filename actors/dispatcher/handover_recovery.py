"""Handovers cut short: by a restart (settled at start), or by a buyer that ended before letting go (held)."""
from actors.dispatcher.handover import _Handovers
from actors.dispatcher.handover_records import _record
from actors.dispatcher.policy import Handover
from runtime.leases import ship_lease
from runtime.state import BaseState


class _HandoverRecovery(_Handovers):
    """Dispatcher layer: `_settle_handovers()` at start, `_on_buyer_finished(state)` from the finish listener."""

    async def _settle_handovers(self) -> None:
        """Each recorded handover: still leased by its buyer, it is served again; with its receiver, settled; with
        nobody (held), delivered again. Then every waiting buyer is served."""
        async with self._hand_lock:
            for ship, record in list(self._dispatcher_state().handovers.items()):
                holders = self._supervisor.leases.snapshot().get(ship_lease(ship), [])
                if record.buyer in holders:
                    continue
                if holders:
                    await self._settle_handover(record, record.handed)
                else:
                    await self._deliver(record)
        await self._adopt_orders()
        await self._serve_waiting()

    def _on_buyer_finished(self, state: BaseState) -> None:
        """A buyer ended with ships it never let go of (failed or cancelled): hold them before the dispatcher's next
        look (the change is queued before the nudge that follows a finish)."""
        handovers = state.ship_handovers()
        if handovers:
            why = f"the order ended ({state.status.value}) before handing it over"
            records = [self._plan(state.actor_id, handover, why) for handover in handovers]
            self._in_background(self._hold_orphans(records))

    async def _hold_orphans(self, records: list[Handover]) -> None:
        await self._change_dispatcher(lambda d: [_record(d, record) for record in records])
        async with self._hand_lock:
            for record in records:
                await self._settle_handover(record, record.handed)
