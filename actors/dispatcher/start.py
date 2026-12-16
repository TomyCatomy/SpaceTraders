"""`StartOperation`: the one start door. Everything is checked before anything is bought, cancelled or started."""
from actors.dispatcher.policy import Assignment, DispatcherState
from actors.dispatcher.replaceable import replaceable
from actors.dispatcher.start_recover import _StartRecovery
from actors.multi_ship import ShipLeased
from actors.operations import (
    OperationStatus,
    Origin,
    Plan,
    check_kind_limits,
    check_limits,
    make_plan,
    needs,
    note,
    shipyard_need,
)
from runtime.control import CommandResult, Conflict, StartOperation, request
from runtime.events import EventType
from runtime.leases import LeaseConflict
from runtime.state import BaseState

_OPERATOR = Origin(by="operator")


class _Starting(_StartRecovery):
    """Dispatcher layer: `_start_operation`. With ships of ours the operation starts at once (buy entries then
    order their ships into it); with only buy entries it exists as a record and starts on its first ship."""

    async def _start_operation(self, command: StartOperation) -> CommandResult:
        plan = make_plan(command)
        fleet = self._known(plan.ships)
        self._check_roles(plan.kind, plan.slots, fleet)
        self._check_start_world(plan)
        holders = self._holders(command, plan)
        if not plan.ships:
            return await self._start_pending(command, plan)
        await self._free(holders)
        state = self._build_operation(plan.kind, plan.params, plan.slots, fleet)
        self._check_state_limits(state)
        try:
            self._supervisor.add(state)
        except LeaseConflict as error:
            raise ShipLeased(str(error)) from error
        await self._supervisor.update(self.actor_id, self._started(command, plan, state))
        self._supervisor.emit(EventType.JOB_STARTED, self._dispatcher_state(), detail={
            "ship": plan.ships[0], "job": plan.kind.name, "job_actor_id": state.actor_id, "job_kind": state.kind,
            "manual": True})
        return await self._with_buys(command, plan, state.actor_id, state)

    async def _start_pending(self, command: StartOperation, plan: Plan) -> CommandResult:
        async with self._starts_lock:
            operation_id = await self._new_pending(plan, command.title, command.labels, self._plan_system(plan),
                                                  plan.buys)
            return await self._with_buys(command, plan, operation_id, None)

    async def _with_buys(self, command: StartOperation, plan: Plan, operation_id: str,
                         state: BaseState | None) -> CommandResult:
        ordered = await self._order_buys(operation_id, plan.buys, queued=state is None)
        if isinstance(ordered, CommandResult):
            if state is None:
                await self._drop_pending(operation_id, ordered.error or "its ships could not be ordered",
                                         OperationStatus.FAILED)
            return ordered
        if ordered:
            await self._orders_recorded(operation_id, ordered)
        done = self._done(plan.ships, operation_id, state)
        return done.model_copy(update={"actor_ids": [operation_id, *ordered]})

    def _check_start_world(self, plan: Plan) -> None:
        """Limits, then what the kind and each buy entry need from the cache (`no_market_data`, `no_shipyard`)."""
        reader = getattr(self._supervisor.ctx.cache, "reader", None)
        system = self._plan_system(plan)
        check_kind_limits(plan.kind.name, lambda per: plan.params.get(per), self._supervisor.running(),
                          self._dispatcher_state().starts, system, reader)
        unmet = [n for n in needs(plan.kind.name, reader, system) if not n.ok]
        unmet += [n for b in plan.buys if not b.detail.shipyard  # a named yard is read where it is
                  and not (n := shipyard_need(reader, b.detail.type, b.detail.system)).ok]
        if unmet:
            raise unmet[0].refusal()

    def _plan_system(self, plan: Plan) -> str | None:
        """Where the operation will work: its first ship's system, else where its bought ships are expected."""
        return self._dispatcher_state().ships[plan.ships[0]].system if plan.ships else plan.buy_system()

    def _check_state_limits(self, state: BaseState) -> None:
        reader = getattr(self._supervisor.ctx.cache, "reader", None)
        check_limits(state, self._supervisor.running(), self._dispatcher_state().starts, reader)

    def _holders(self, command: StartOperation, plan: Plan) -> dict[str, str]:
        """Who holds each of the ships (ship -> the one actor `replace` would stop); refused unless `replace` is set."""
        d = self._dispatcher_state()
        holders = {ship: holder for ship in plan.ships if (holder := replaceable(self._supervisor, d, ship))}
        if holders and not command.replace:
            body = {**command.model_dump(mode="json", exclude_defaults=True), "replace": True}
            raise Conflict(f"{sorted(holders)} work in other operations ({sorted(set(holders.values()))}): `replace` "
                           f"stops them", "needs_replace", sorted(set(holders.values())),
                           [request("start it and stop them", "POST", "/operations", body)])
        return holders

    async def _free(self, holders: dict[str, str]) -> None:
        """Stop the single-ship operations in the way, their ships held meanwhile (a crash leaves them held)."""
        for ship, holder in holders.items():
            await self._hold([ship])
        for holder in sorted(set(holders.values())):
            await self._supervisor.cancel(holder)
            await self._unassign(holder)

    def _started(self, command: StartOperation, plan: Plan, state: BaseState):
        now, lead = self._supervisor.ctx.clock.now(), plan.ships[0]
        pool = plan.kind.run_mode == "copies"

        def change(d: DispatcherState) -> None:
            record = note(d.operations, state, now, origin=_OPERATOR, job=plan.kind.name)
            update = {k: v for k, v in (("title", command.title), ("labels", command.labels or None)) if v}
            d.operations[record.id] = record.model_copy(update=update)
            d.held = [s for s in d.held if s not in plan.ships]
            for ship in plan.ships:
                d.retry_after.pop(ship, None)
            if not pool:  # a job the dispatcher settles when it ends
                d.assignments[lead] = Assignment(actor_id=state.actor_id, job=plan.kind.name, started_at=now)
        return change
