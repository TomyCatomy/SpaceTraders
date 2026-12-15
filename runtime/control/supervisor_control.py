"""SupervisorControl: commands applied to a Supervisor; and the lease snapshot."""
import json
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
    PauseActor,
    ResumeActor,
    StartActor,
)
from runtime.events import EventBus
from runtime.leases import SHIP_PREFIX, LeaseConflict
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
        return CommandResult(ok=False, error=f"{command.type} is not supported without a dispatcher",
                             error_kind=ErrorKind.UNSUPPORTED)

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
            return CommandResult(ok=False, error=f"{type(error).__name__}: {error}", error_kind=kind)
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
            return _failed(command.actor_id, f"{type(error).__name__}: {error}", kind)
        return CommandResult(ok=True, actor_id=command.actor_id, actor_ids=[s.actor_id for s in states],
                             state=states[0].model_dump(mode="json"))

    def _refuse_control(self, actor_id: str) -> CommandResult | None:
        current = self._supervisor.get(actor_id)
        if current is None:
            return _failed(actor_id, f"unknown actor {actor_id}", ErrorKind.NOT_FOUND)
        if current.finished:
            return _failed(actor_id, f"actor already finished ({current.status.value})", ErrorKind.CONFLICT)
        return None

    @property
    def events(self) -> EventBus:
        """The supervisor's event bus (runtime/events.py), for front ends that stream actor changes."""
        return self._supervisor.events

    def actors(self) -> list[dict[str, Any]]:
        return self._supervisor.snapshot()

    def actor(self, actor_id: str) -> dict[str, Any] | None:
        state = self._supervisor.get(actor_id)
        return None if state is None else state.model_dump(mode="json")

    def leases(self) -> list[dict[str, Any]]:
        return lease_snapshot(self._supervisor)

    def ships(self) -> list[dict[str, Any]]:
        return []

    def stalled(self, minutes: float) -> dict[str, Any]:
        now = self._supervisor.ctx.clock.now()
        running = self._supervisor.running()
        return {"minutes": minutes, "ships": [], "parked": parked_actors(running),
                "actors": stalled_actors(running, now, timedelta(minutes=minutes))}

    def policy(self) -> dict[str, Any]:
        return {}

    def jobs(self) -> list[dict[str, str]]:
        return []

    def pools(self) -> list[dict[str, Any]]:
        return []

    def pool(self, actor_id: str) -> dict[str, Any] | None:
        return None

    def orders(self, finished: bool = False) -> list[dict[str, Any]]:
        return []

    def rescan(self) -> None:
        pass


def _failed(actor_id: str, error: str, kind: ErrorKind) -> CommandResult:
    return CommandResult(ok=False, actor_id=actor_id, error=error, error_kind=kind)


def lease_snapshot(supervisor: Supervisor) -> list[dict[str, Any]]:
    """The persisted leases joined with the cache's ships (`store.lease_holders_with_ships()`), JSON-ready."""
    store = supervisor.store
    ships = {(row.ship, row.actor_id): row for row in store.lease_holders_with_ships()}
    return [_lease_entry(supervisor, ships, resource, actor_id)
            for resource, holders in store.leases().items() for actor_id in holders]


def _lease_entry(supervisor: Supervisor, ships: dict, resource: str, actor_id: str) -> dict[str, Any]:
    ship = resource.removeprefix(SHIP_PREFIX) if resource.startswith(SHIP_PREFIX) else None
    row = ships.get((ship, actor_id))
    holder = supervisor.get(actor_id)
    cached = row.cached if row is not None else None
    return {"resource": resource, "ship": ship, "actor_id": actor_id,
            "actor_kind": row.actor_kind if row is not None else (holder.kind if holder else None),
            "actor_paused": bool(holder and holder.paused),
            "ship_data": json.loads(cached.data) if cached is not None else None,
            "ship_fetched_at": cached.fetched_at.isoformat() if cached is not None else None}
