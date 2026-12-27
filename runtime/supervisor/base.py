"""The supervisor's base layer: its state, properties and events."""
import asyncio
import dataclasses
import logging
from typing import Any, Callable, Self

from runtime.actor import ActorRunner, StepContext
from runtime.events import EventBus, EventType, RuntimeEvent
from runtime.leases import LeaseTable
from runtime.state import BaseState
from runtime.store import StateStore

log = logging.getLogger(__name__)


class _SupervisorBase:
    """The supervisor's state and properties, and the events it publishes about its actors."""

    def __init__(self, ctx: StepContext, store: StateStore, max_restarts: int = 3, restart_delay: float = 5.0,
                 events: EventBus | None = None):
        self._ctx = dataclasses.replace(ctx, supervisor=self)
        self._store = store
        self._max_restarts, self._restart_delay = max_restarts, restart_delay
        self._runners: dict[str, ActorRunner] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._fatal: asyncio.Future | None = None
        self._stopping = False  # set by stop(): no actor is started any more
        self._finish_listeners: list[Callable[[BaseState], None]] = []
        self.leases = LeaseTable(clock=ctx.clock)
        self.events = events or EventBus(clock=ctx.clock)

    @property
    def store(self) -> StateStore:
        return self._store

    @property
    def ctx(self) -> StepContext:
        return self._ctx

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.stop()

    def emit(self, type: EventType, state: BaseState, **fields: Any) -> None:
        """Publish an event about a top-level actor (`RuntimeEvent.for_actor`). Never raises."""
        try:
            bus = self.events
            bus.publish(RuntimeEvent.for_actor(type, state, bus.now(), include_state=bus.wants_state, **fields))
        except Exception:  # noqa: BLE001 - observers must never break an actor
            log.exception("could not publish %s for actor %s", type, state.actor_id)

    def committed(self, state: BaseState, previous: BaseState | None = None) -> None:
        """Called by the runner right after it saved a committed state: after a step (`previous` None) or after a
        control change (`previous`: the state before it). Publishes the matching event."""
        if previous is None:
            self.emit(EventType.STEP, state)
        elif state.finished and not previous.finished:
            self.emit(EventType.CANCELLED, state)
        elif state.paused != previous.paused:
            self.emit(EventType.PAUSED if state.paused else EventType.RESUMED, state)
        else:
            self.emit(EventType.UPDATED, state)

    def snapshot(self) -> list[dict[str, Any]]:
        """Live state of every running actor, JSON-ready (includes `waiting_for`)."""
        # copied first: sync HQ routes call this from a worker thread while the loop starts and ends actors
        return [runner.state.model_dump(mode="json") for runner in list(self._runners.values())]

    def _fatal_future(self) -> asyncio.Future:
        if self._fatal is None:
            self._fatal = asyncio.get_running_loop().create_future()
        return self._fatal

    def _stored(self, actor_id: str) -> BaseState:
        """The stored state of an actor; KeyError for an unknown one."""
        state = self._store.get(actor_id)
        if state is None:
            raise KeyError(actor_id)
        return state
