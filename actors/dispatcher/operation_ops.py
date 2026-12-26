"""The operation commands: add, remove, stop and edit (the move is in moves.py), whatever the kind."""
from actors.dispatcher.members import _inits
from actors.dispatcher.moves import _Moves
from actors.dispatcher.policy import DispatcherState
from actors.dispatcher.site_ops import _SiteOps
from actors.multi_ship import NotAPool
from actors.operations import Buy, OperationStatus, is_operation, kind_info, note
from actors.operations.live import actors_to_change, checked, setter
from runtime.control import (
    AddMembers,
    CommandResult,
    ErrorKind,
    RemoveMembers,
    StopOperation,
    UpdateOperation,
    failure,
    request,
)
from runtime.leases import ship_lease


class _OperationOps(_SiteOps, _Moves):
    """Dispatcher layer: AddMembers, RemoveMembers, StopOperation and UpdateOperation over the members protocol and
    the supervisor. Ships taken out are held (`release`: left idle), so automation never sees them in between."""

    async def _add_members(self, command: AddMembers) -> CommandResult:
        if command.ships and self._pending_start(command.operation_id):
            return failure(
                f"operation {command.operation_id} is still starting: it has no actor until its first bought ship "
                f"arrives, so ships of ours cannot join yet", ErrorKind.CONFLICT, code="operation_starting",
                blocked_by=self._orders_for(command.operation_id),
                fix=[request("wait for its first ship, then add yours", "GET", f"/operations/{command.operation_id}"),
                     request("or stop it and start it with these ships", "DELETE",
                             f"/operations/{command.operation_id}")])
        if command.ships:
            await self._members_control().add(command.operation_id, command.role, command.ships, site=command.site,
                                              mode=command.mode, sale=command.sale, drift=command.drift,
                                              inits=_inits(command.inits) or None)
        added = await self._added(command.ships, command.operation_id)
        return await self._buy_members(command, added) if command.buy else added

    async def _buy_members(self, command: AddMembers, added: CommandResult) -> CommandResult:
        """One order per `buy` entry with `then` = the operation (checked before anything is bought); a refusal
        cancels the orders already started."""
        buys = [Buy(command.role, d.model_copy(update={"site": d.site or command.site, "mode": d.mode or command.mode}))
                for d in command.buy]
        ordered = await self._order_buys(command.operation_id, buys)
        if isinstance(ordered, CommandResult):
            return ordered
        await self._orders_recorded(command.operation_id, ordered)
        return added.model_copy(update={"actor_ids": [command.operation_id, *ordered]})

    async def _remove_members(self, command: RemoveMembers) -> CommandResult:
        ships = self._members_control().pick(command.operation_id, command.role, command.ships, command.count)
        removal = await self._remove_held(command.operation_id, ships, command.finish_task, not command.release)
        return self._done(ships, command.operation_id, self._supervisor.get(command.operation_id),
                          self._finishing(removal, ships))

    async def _stop_operation(self, command: StopOperation) -> CommandResult:
        record = self._records_by_id().get(command.operation_id)
        live = self._supervisor.get(command.operation_id)
        if record is None and (live is None or live.finished):
            return _unknown(command.operation_id)  # a running actor without a record (a bare job) is still stopped
        state = None if record is not None and record.finished else live
        if state is None and command.operation_id in self._dispatcher_state().starts:
            await self._stop_orders(command.operation_id)  # waiting for its first ship: no actor to cancel
            await self._drop_pending(command.operation_id, "stopped by the operator", OperationStatus.STOPPED)
            return self._done([], command.operation_id)
        if state is None or state.finished:
            return self._done([], command.operation_id)  # already over: nothing to do
        await self._stop_orders(command.operation_id)
        ships = [m.ship for m in state.members() if not m.lent]
        held = [] if command.release else await self._hold(ships)
        if command.release:  # before the cancel: a scan in between would hold the ship of a cancelled job
            await self._unassign(command.operation_id, state.tree_claims())
        await self._supervisor.cancel(command.operation_id)
        if command.release:
            await self._unassign(command.operation_id, state.tree_claims())
            await self._release(ships)
        self._supervisor.nudge(self.actor_id)
        return self._done(held or ships, command.operation_id, self._supervisor.get(command.operation_id))

    async def _unassign(self, operation_id: str, claims: set[str] = frozenset()) -> None:
        """A stopped dispatcher job would hold its ship on the next scan (`_settle`): forget the assignment, whether
        it names the operation or a ship the operation's tree leases (`claims`)."""
        def change(state: DispatcherState) -> None:
            kept = {s: a for s, a in state.assignments.items()
                    if a.actor_id != operation_id and ship_lease(s) not in claims}
            state.assignments = kept
        await self._change_dispatcher(change)

    async def _update_operation(self, command: UpdateOperation) -> CommandResult:
        if command.operation_id not in self._records_by_id():
            return _unknown(command.operation_id)
        if command.target is not None and (refused := await self._set_target(command)) is not None:
            return refused
        if command.params is not None:
            await self._live_params(command)
        await self._change_dispatcher(_edit(command, self._supervisor.get, self._supervisor.ctx.clock.now()))
        return self._done([], command.operation_id)

    async def _live_params(self, command: UpdateOperation) -> None:
        """Set the kind's live params on the running operation (a pool's template and copies): checked first."""
        record = self._records_by_id()[command.operation_id]
        state = None if record.finished else self._supervisor.get(command.operation_id)
        if state is None or state.finished:
            raise NotAPool(f"operation {command.operation_id} is not running: its params cannot change")
        values = checked(kind_info(record.kind), command.params)
        for actor_id in actors_to_change(state, self._supervisor.get):
            await self._supervisor.update(actor_id, setter(values))
        kept = {k: v for k, v in values.items() if not isinstance(v, dict)}  # a big map stays on the actor only
        merged = record.model_copy(update={"params": {**record.params, **kept}})
        await self._change_dispatcher(lambda d: d.operations.__setitem__(record.id, merged))


def _unknown(operation_id: str) -> CommandResult:
    return failure(f"unknown operation {operation_id}", ErrorKind.NOT_FOUND, code="unknown_operation",
                   actor_id=operation_id)


def _edit(command: UpdateOperation, lookup, now):
    def change(state: DispatcherState) -> None:
        record = state.operations.get(command.operation_id)
        live = lookup(command.operation_id)
        if record is None and live is not None and is_operation(live):
            record = note(state.operations, live, now, adopted=True)
        if record is None:
            return
        update = {k: v for k, v in (("title", command.title), ("labels", command.labels)) if v is not None}
        state.operations[record.id] = record.model_copy(update=update)
    return change
