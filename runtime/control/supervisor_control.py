"""SupervisorControl: commands applied to a Supervisor; and the lease snapshot."""
from datetime import timedelta
from typing import Any

from pydantic import ValidationError

from runtime.actor import actor_for
from runtime.control.commands import (
    CancelActor,
    Command,
    CommandResult,
    Conflict,
    ErrorKind,
    Fix,
    PauseActor,
    ResumeActor,
    StartActor,
)
from runtime.control.errors import failure, request
from runtime.control.lease_view import lease_snapshot
from runtime.events import EventBus
from runtime.leases import LeaseConflict
from runtime.stalled import parked_actors, stalled_actors
from runtime.state import BaseState, state_from_dict
from runtime.supervisor import Supervisor


class SupervisorControl:
    """The actor commands and snapshots over a Supervisor. The Dispatcher extends it; alone it has no policy."""

    def __init__(self, supervisor: Supervisor):
        self._supervisor = supervisor

    async def execute(self, command: Command) -> CommandResult:
        if isinstance(command, StartActor):
            return self._start(command)
        if isinstance(command, (PauseActor, ResumeActor, CancelActor)):
            return await self._control(command)
        return failure(f"{command.type} is not supported without a dispatcher", ErrorKind.UNSUPPORTED,
                       code="unsupported")

    async def read(self, state: BaseState) -> BaseState:
        """Run a one-shot actor (a fetch) to its end and return its final state."""
        self._supervisor.add(state)
        return await self._supervisor.wait(state.actor_id)

    def _check_start(self, command: StartActor, state: BaseState) -> None:
        """Raise ValueError (or LookupError) if `state` may not be started. Subclasses add their own checks."""
        actor_for(state)
        if state.finished:
            raise ValueError(f"a new actor must be RUNNING, not {state.status.value}")
        if self._supervisor.get(state.actor_id) is not None:
            raise Conflict(f"actor {state.actor_id} already exists")

    def _start(self, command: StartActor) -> CommandResult:
        try:
            state = state_from_dict(command.state)
            self._check_start(command, state)
            self._supervisor.add(state)
        except (ValueError, LookupError, ValidationError, LeaseConflict) as error:
            kind = ErrorKind.CONFLICT if isinstance(error, (Conflict, LeaseConflict)) else ErrorKind.INVALID
            return failure(error, kind, fix=self._freeing_fix(error))
        return CommandResult(ok=True, actor_id=state.actor_id, actor_ids=[state.actor_id],
                             state=state.model_dump(mode="json"))

    async def _control(self, command: PauseActor | ResumeActor | CancelActor) -> CommandResult:
        refused = self._refuse_control(command.actor_id)
        if refused is not None:
            return refused
        operation = {"pause": self._supervisor.pause, "resume": self._supervisor.resume,
                     "cancel": self._supervisor.cancel}[command.type]
        try:
            states = await operation(command.actor_id)
        except (KeyError, RuntimeError) as error:  # vanished meanwhile, or stopped before the change applied
            kind = ErrorKind.NOT_FOUND if isinstance(error, KeyError) else ErrorKind.CONFLICT
            return failure(error, kind, code="unknown_actor" if kind is ErrorKind.NOT_FOUND else "operation_finished",
                           actor_id=command.actor_id)
        return CommandResult(ok=True, actor_id=command.actor_id, actor_ids=[s.actor_id for s in states],
                             state=states[0].model_dump(mode="json"))

    def _refuse_control(self, actor_id: str) -> CommandResult | None:
        current = self._supervisor.get(actor_id)
        if current is None:
            return failure(f"unknown actor {actor_id}", ErrorKind.NOT_FOUND, code="unknown_actor", actor_id=actor_id)
        if current.finished:
            return failure(f"actor already finished ({current.status.value})", ErrorKind.CONFLICT,
                           code="operation_finished", actor_id=actor_id)
        return None

    def _freeing_fix(self, error: Exception) -> list[Fix] | None:
        """For a lease conflict: stop the top-level actor that holds the resource."""
        holder = self._supervisor.get(getattr(error, "holder", None) or "")
        while holder is not None and holder.parent_id is not None:
            holder = self._supervisor.get(holder.parent_id)
        return holder and [request("stop the actor holding it", "DELETE", f"/operations/{holder.actor_id}")]

    @property
    def events(self) -> EventBus:
        """The supervisor's event bus (runtime/events.py), for front ends that stream actor changes."""
        return self._supervisor.events

    def live_states(self) -> list[BaseState]:  # every running actor's, spawned too; read only, on the event loop
        return self._supervisor.running()

    def actors(self) -> list[dict[str, Any]]:
        return self._supervisor.snapshot()

    def actor(self, actor_id: str) -> dict[str, Any] | None:
        state = self._supervisor.get(actor_id)
        return None if state is None else state.model_dump(mode="json")

    def leases(self) -> list[dict[str, Any]]:
        return lease_snapshot(self._supervisor)

    def stalled(self, minutes: float) -> dict[str, Any]:
        now, running = self._supervisor.ctx.clock.now(), self._supervisor.running()
        return {"minutes": minutes, "ships": [], "parked": parked_actors(running),
                "actors": stalled_actors(running, now, timedelta(minutes=minutes))}

    def automation(self) -> dict[str, Any]:
        return {}

    def orders(self, finished: bool = False) -> list[dict[str, Any]]:
        return []

    def operations(self, finished: bool = False, internal: bool = False) -> list[dict[str, Any]]:
        return []

    def operation(self, operation_id: str) -> dict[str, Any] | None:
        return None

    def fleet_ships(self, state: str | None = None, operation: str | None = None,
                    system: str | None = None) -> list[dict[str, Any]]:
        return []

    def fleet_ship(self, symbol: str) -> dict[str, Any] | None:
        return None

    def refuse_ships(self, symbols: list[str], verb: str) -> CommandResult | None:
        return None

    def operation_sites(self, operation_id: str) -> list[dict[str, Any]] | None:
        return None

    def operation_kinds(self, internal: bool = False) -> list[dict[str, Any]]:
        return []

    def rescan(self) -> None:
        pass

