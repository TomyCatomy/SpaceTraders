"""`current_actor`: the id of the top-level actor whose step is running (set by its runner), for write-back."""
from contextvars import ContextVar

current_actor: ContextVar[str | None] = ContextVar("current_actor", default=None)
