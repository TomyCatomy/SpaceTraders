"""Request priorities, set per actor, and the listener told about an actor's queued requests."""
from contextvars import ContextVar
from enum import IntEnum
from typing import Protocol


class Priority(IntEnum):
    """Lower runs sooner."""
    CRITICAL = 0
    AHEAD = 5  # ahead of the many small traders: large-hold trades, the one explore controller
    INCOME = 10
    MOVEMENT = 20
    BACKGROUND = 30


_RETRY_PRIORITY = -1  # rate-limited requests go back to the very front


class RequestListener(Protocol):
    """Told when the current task starts and stops waiting on the API (used for status display)."""

    def on_queued(self, description: str) -> None: ...

    def on_finished(self) -> None: ...


# Set once per actor task; every request made from that task inherits them.
request_priority: ContextVar[int] = ContextVar("request_priority", default=Priority.MOVEMENT)


# The top-level actor's kind (set by its runner): what `RequestRecord.source` names. None outside actors.
request_source: ContextVar[str | None] = ContextVar("request_source", default=None)


request_listener: ContextVar[RequestListener | None] = ContextVar("request_listener", default=None)
