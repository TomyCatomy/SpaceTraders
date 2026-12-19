"""Handing bought ships to their receivers (`BaseState.ship_handovers`), never leaving them idle in between."""
import asyncio
from typing import Callable

from actors.dispatcher.handover_records import _first_started, _record, _settled
from actors.dispatcher.holds import _assigned
from actors.dispatcher.policy import DispatcherState, Handover
from actors.dispatcher.receivers import receiver_label
from actors.dispatcher.starts import _Starts
from actors.jobs import ShipInfo
from actors.multi_ship import AllocationError
from actors.operations import Origin
from runtime.events import EventType
from runtime.leases import LeaseConflict
from runtime.state import BaseState, HandActor, Handed, HandHold, HandJob, ShipHandover

_FAILURES = (AllocationError, LeaseConflict, LookupError, ValueError)


class _Handovers(_Starts):
    """
    Dispatcher layer: whenever a top-level actor (a BuyShips with `then`) holds ships only to hand them over, each one
    goes, in order: (1) its receiver is chosen (a job built, a pool or extraction checked; held with the reason when
    there is none) and recorded in `handovers`, with the ship held; (2) the buyer lets go of it (`hand_over`, its
    lease shrinks at once); (3) it is delivered (job started, added to the pool or extraction; held if that fails);
    (4) the buyer learns where it went, then the record is dropped. A crash leaves the ship leased by the buyer, or
    held with its record (delivered again at start), or with its receiver: never idle, never with two owners.
    A buyer that ends before letting go (failed, cancelled) has its ships held.

    A receiver that is stored unfinished but has no task yet (not resumed after a restart, or its task stopped by a
    shutdown) is not a refusal: its ships wait, with the buyer (not yet planned) or held with their record (not yet
    delivered), and are handed over once the receiver starts (`_retry_deferred`, on its STARTED event). Only a
    receiver that has finished, does not exist or does not take ships makes the ship held, with the reason.
    """

    def _init_handovers(self) -> None:
        self._hand_lock = asyncio.Lock()

    async def _serve(self, state: BaseState) -> None:
        await super()._serve(state)
        if state.ship_handovers():
            await self._hand_over_from(state.actor_id)

    async def _hand_over_from(self, buyer: str) -> None:
        async with self._hand_lock:
            live = self._supervisor.get(buyer)
            for handover in [] if live is None or live.finished else live.ship_handovers():
                waits = self._not_running_yet(getattr(handover.then, "actor", None))
                self._deferred |= waits
                if not waits:
                    await self._hand_one(buyer, handover)

    async def _retry_deferred(self) -> None:
        """A receiver started: serve the handovers that waited for one (recorded ones first, then the buyers')."""
        await super()._retry_deferred()
        if self._deferred:
            self._deferred = False
            await self._settle_handovers()

    async def _hand_one(self, buyer: str, handover: ShipHandover) -> None:
        record = self._plan(buyer, handover)
        await self._change_dispatcher(lambda d: _record(d, record))
        await self._let_go(buyer, record.ship, None)
        await self._deliver(record)

    def _plan(self, buyer: str, handover: ShipHandover, why: str | None = None) -> Handover:
        info = ShipInfo.model_validate(handover.info)
        try:
            handed, job = (Handed(to="held", reason=why), None) if why else self._receiver(handover, info)
        except _FAILURES as error:
            handed, job = Handed(to="held", reason=f"{type(error).__name__}: {error}"), None
        return Handover(buyer=buyer, ship=handover.ship, info=info, then=handover.then, handed=handed, job=job)

    def _receiver(self, handover: ShipHandover, info: ShipInfo) -> tuple[Handed, BaseState | None]:
        then = handover.then
        if isinstance(then, HandHold):
            return Handed(to="held"), None
        if isinstance(then, HandJob):
            job = self._build_job(then.job, then.params, info)
            return Handed(to="job", actor_id=job.actor_id, job=then.job), job
        if self._pending_start(then.actor):  # no actor yet: this first ship makes it
            job = self._first_delivery(then, info)
            return Handed(to="operation", actor_id=job.actor_id), job
        return Handed(to=receiver_label(then, self._supervisor), actor_id=then.actor), None

    async def _let_go(self, buyer: str, ship: str, handed: Handed | None) -> None:
        """The buyer stops claiming `ship` (its live lease shrinks with the change) and learns where it went."""
        def change(state: BaseState) -> None:
            state.hand_over(ship, handed)
            if not state.finished:
                self._supervisor.leases.lease(state.actor_id, state.parent_id, state.tree_claims())  # shrinks
        await self._supervisor.update(buyer, change)
        self._supervisor.nudge(buyer)

    async def _deliver(self, record: Handover) -> None:
        handed = record.handed
        if handed.to != "held":
            try:
                await self._send(record)
            except _FAILURES as error:
                if self._not_running_yet(getattr(record.then, "actor", None)):
                    self._deferred = True  # the ship stays held, with its record, until the receiver runs
                    return
                handed = Handed(to="held", reason=f"{handed.to} {handed.actor_id}: {type(error).__name__}: {error}")
        await self._settle_handover(record, handed)

    async def _send(self, record: Handover) -> None:
        handed, then = record.handed, record.then
        if record.job is not None and not self._joins_built(record):
            return await self._start_handed_job(record)
        await self._members_control(self._fleet_with(record)).add(handed.actor_id, then.role, [record.ship],
                                                                  site=then.site, mode=then.mode)

    def _joins_built(self, record: Handover) -> bool:
        """The operation's first delivery built its actor: this ship joins it. A stopped start takes no ship."""
        if record.handed.to != "operation" or not isinstance(then := record.then, HandActor):
            return False
        if (built := self._supervisor.get(then.actor)) is not None:
            return record.ship not in {m.ship for m in built.members()}
        if not self._pending_start(then.actor):
            raise LookupError(f"operation {then.actor} was stopped before its first ship arrived")
        return False

    async def _start_handed_job(self, record: Handover) -> None:
        """Start the job built for the ship (unless it was, before a crash) and record it as an assignment."""
        job, now = record.job, self._supervisor.ctx.clock.now()
        if self._supervisor.get(job.actor_id) is None:
            self._supervisor.add(job)
        if record.handed.to == "operation":  # the first ship of an operation bought before it existed
            return await self._change_dispatcher(lambda d: _first_started(d, job, now))
        await self._supervisor.update(
            self.actor_id, _assigned(record.ship, record.handed.job, job, now, Origin(by="purchase")))

    def _fleet_with(self, record: Handover) -> Callable[[], dict[str, ShipInfo]]:
        """The last scan, plus the bought ship (the scan may not have seen it yet)."""
        return lambda: {**self._dispatcher_state().ships, record.ship: record.info}

    async def _settle_handover(self, record: Handover, handed: Handed) -> None:
        """Tell the buyer where the ship went, then drop the record (a crash in between settles it again)."""
        await self._let_go(record.buyer, record.ship, handed)
        await self._change_dispatcher(lambda d: _settled(d, record.ship, handed))
        self._supervisor.nudge(self.actor_id)
        self._supervisor.emit(EventType.SHIP_HANDED, self._dispatcher_state(), detail={
            "ship": record.ship, "buyer": record.buyer, **handed.model_dump(mode="json")})

    async def _change_dispatcher(self, change: Callable[[DispatcherState], None]) -> None:
        def apply(state: BaseState) -> None:
            if isinstance(state, DispatcherState):
                change(state)
        await self._supervisor.update(self.actor_id, apply)
