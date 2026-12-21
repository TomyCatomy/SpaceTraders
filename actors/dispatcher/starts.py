"""Building an operation's state for `StartOperation`, and starting one that waited for its first bought ship."""
from collections.abc import Mapping
from typing import Any

from actors.dispatcher.lending import _Lending
from actors.jobs import JobContext, ShipInfo
from actors.multi_ship import MultiShipState, PrerequisitesNotMet, ShipPrerequisites
from actors.operations import OPERATION_KINDS, KindInfo, Slot, job_params
from actors.trade import TradeState
from runtime.leases import ship_lease
from runtime.state import BaseState, HandActor

Slots = dict[str, list[Slot]]


class _Starts(_Lending):
    """Dispatcher layer: `_build_operation` (a pool of copies, or the kind's job over its lead ship and the others
    named in its params) and `_first_delivery` (the operation of a pending start, built for its first ship)."""

    def _build_operation(self, kind: KindInfo, params: dict[str, Any], slots: Slots, fleet: Mapping[str, ShipInfo],
                         actor_id: str | None = None, unleased: tuple[str, ...] = ()) -> BaseState:
        """The state to start for these ships (not started, not leased). Raises an AllocationError: a ship that
        does not meet its role's prerequisites, a job that declines or does not build."""
        infos = {slot.ship: fleet[slot.ship] for found in slots.values() for slot in found}
        self._check_roles(kind, slots, infos)
        context = self._start_context(infos, unleased)
        if kind.run_mode == "copies":
            state = self._pool(kind, params, list(infos), infos, context)
        else:
            lead, named = job_params(kind.name, params, slots)
            state = self._build_job(kind.name, named, infos[lead], context)
        if actor_id is not None:
            state.actor_id = actor_id
        return state

    def _check_roles(self, kind: KindInfo, slots: Slots, infos: Mapping[str, ShipInfo]) -> None:
        """Every ship meets the prerequisites of its role (`prerequisites_not_met`)."""
        _check_prerequisites(kind, slots, infos)

    def _start_context(self, infos: Mapping[str, ShipInfo], unleased: tuple[str, ...] = ()) -> JobContext:
        """`unleased`: ships being let go by their buyer, which the job must not see as taken."""
        ctx = self._supervisor.ctx
        free = {ship_lease(s) for s in unleased}
        leases = {r: h for r, h in self._supervisor.leases.snapshot().items() if r not in free}
        return JobContext(now=ctx.clock.now(), cache=ctx.cache, leases=leases,
                          idle_ships=dict(infos), running_states=self._supervisor.running)

    def _pool(self, kind: KindInfo, params: dict[str, Any], ships: list[str], infos: Mapping[str, ShipInfo],
              context: JobContext) -> MultiShipState:
        """A pool running `kind` on each ship: the template is the first ship's job (`scout`) or trade, forever."""
        if kind.name == "trade":
            template: BaseState = TradeState(ship=ships[0], rounds=None, **params)
        else:
            template = self._build_job(kind.name, params, infos[ships[0]], context)
        role = next(iter(kind.roles.values()))
        return MultiShipState(template=template, prerequisites=ShipPrerequisites.model_validate(role.prerequisites),
                              ships=ships)

    def _first_delivery(self, then: HandActor, info: ShipInfo) -> BaseState:
        """The operation a pending start becomes with its first ship, `info`, in role `then.role`."""
        pending = self._dispatcher_state().starts[then.actor]
        slots = {then.role: [Slot(info.symbol, then.site, then.mode)]}
        fleet = {**self._dispatcher_state().ships, info.symbol: info}
        return self._build_operation(OPERATION_KINDS[pending.kind], pending.params, slots, fleet, then.actor,
                                    unleased=(info.symbol,))

    def _pending_start(self, actor_id: str | None) -> bool:
        """Whether `actor_id` is an operation that waits for its first ship (no actor, a record and its params)."""
        return actor_id is not None and actor_id in self._dispatcher_state().starts \
            and self._supervisor.get(actor_id) is None


def _check_prerequisites(kind: KindInfo, slots: Slots, infos: Mapping[str, ShipInfo]) -> None:
    for role, found in slots.items():
        wanted = ShipPrerequisites.model_validate(kind.roles[role].prerequisites)
        for slot in found:
            if problems := wanted.problems(infos[slot.ship]):
                raise PrerequisitesNotMet(f"{slot.ship} cannot be a {kind.name} {role}: {'; '.join(problems)}")
