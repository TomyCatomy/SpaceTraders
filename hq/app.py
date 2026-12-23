"""
The headquarters HTTP API (FastAPI). A web front end watches the actors, ships and cached markets through it and
sends the top-level instructions (start, pause, resume, cancel actors; set the dispatcher policy), which go to the
`Dispatcher` (runtime/control.py `DispatcherControl`). The dispatcher does not know about HQ.

    app = create_app()                     # real wiring from environment variables (hq/settings.py)
    app = create_app(services=my_factory)  # tests: any async context manager yielding HQServices

NO AUTHENTICATION YET: anyone who can reach the port can command the fleet. `python -m hq` binds 127.0.0.1; add auth
before exposing it any further. OpenAPI docs are served at /docs and /openapi.json.

Command results: `CommandResult` JSON. On failure (`ok=False`) the HTTP status follows `error_kind`: not_found 404,
conflict 409 (lease held, actor finished or exists, dispatcher cannot be cancelled), invalid 422 (unknown kind or job,
state or policy does not validate), unavailable 503, unsupported 501. Every error body (also the routes' own
404s and FastAPI's 422) has `ok`, `error_kind`, `code`, `error`, `fix`, `blocked_by` (hq/errors.py).

Events: `GET /events` streams actor changes as Server-Sent Events (hq/sse.py, runtime/events.py).

The web UI (hq/ui, docs/design/ui.md) is served at /ui/; `/` redirects there (hq/ui_files.py).
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from hq import errors, ui_files
from hq.routes import ROUTERS
from hq.services import ServicesFactory, live_services
from hq.settings import HQSettings

DESCRIPTION = "Watch and command the fleet's actors through the dispatcher. No authentication: bind to localhost only."


def create_app(services: ServicesFactory | None = None, settings: HQSettings | None = None) -> FastAPI:
    """
    `services`: an async context manager factory yielding `HQServices`, entered for the app's lifetime. Default: the
    real wiring (`live_services`) from `settings` (default: `HQSettings.from_env()`).
    """
    settings = settings or (HQSettings.from_env() if services is None else HQSettings())
    app = FastAPI(title="SpaceTraders HQ", version="0.1.0", description=DESCRIPTION,
                  lifespan=_lifespan(services or (lambda: live_services(settings))))
    app.state.settings = settings
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                           allow_headers=["*"])
    errors.install(app)
    for router in ROUTERS:
        app.include_router(router)
    ui_files.install(app)
    return app


def _lifespan(factory: ServicesFactory):
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with factory() as hq:
            app.state.hq = hq
            try:
                yield
            finally:
                close_event_streams(app)  # end every GET /events stream before the actors stop
        app.state.hq = None
    return lifespan


def close_event_streams(app: FastAPI) -> None:
    """End every open `GET /events` stream (each finishes its queued events, then the response ends). Call it when
    the server begins to shut down: servers wait for open responses before running the lifespan's shutdown."""
    hq = getattr(app.state, "hq", None)
    if hq is not None and hq.events is not None:
        hq.events.close()
