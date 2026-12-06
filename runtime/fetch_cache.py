"""
The hook through which fetch actors (actors/fetch.py) read and fill a cache. Nothing implements it yet.

A cache is set on the context, `StepContext(api, clock, cache=my_cache)`, and every fetch actor uses it from then on;
no caller changes. Without one (`cache=None`, the default) every fetch makes its API call.

Contract, for the fetch step of every fetch state (`FetchState` subclasses, recognised by `request.kind`):
1. If `request.max_age` is not None, the step calls `lookup(request)`. A hit is `(result, fetched_at)`; the step uses
   it if `clock.now() - fetched_at <= request.max_age` (it never fetches when the hit is used). `max_age=None` means
   the caller wants the server's current answer: no lookup.
2. Otherwise the step makes its one API call, sets `request.result` and `request.fetched_at` (clock time), and calls
   `store(request)`.

Both run synchronously inside a step, like the store's saves: keep them to a quick local database read or write. If
either raises, the step fails and is retried like any failed step (so `store` may see the same result twice).
`result` is the pydantic model the fetch state declares (e.g. `models.fleet.ship.Ship`); return that type from
`lookup`.
"""
from datetime import datetime
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from actors.fetch import FetchState


class FetchCache(Protocol):
    def lookup(self, request: "FetchState") -> tuple[Any, datetime] | None:
        """The cached answer to `request` and when it was fetched, or None."""

    def store(self, request: "FetchState") -> None:
        """Remember `request.result`, fetched from the API at `request.fetched_at`."""
