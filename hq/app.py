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
state or policy does not validate), unavailable 503, unsupported 501.

Events: `GET /events` streams actor changes as Server-Sent Events (see `events` below and runtime/events.py).
"""
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse

from actors.dispatcher import DispatcherPolicy
from hq.schemas import (
    Accepted,
    ActorCounts,
    ActorView,
    AgentView,
    DispatcherShip,
    EventsSnapshot,
    GoodPrices,
    GoodPriceView,
    Health,
    JobView,
    LeaseView,
    MarketView,
    SchedulerView,
    ShipView,
)
from hq.services import HQServices, ServicesFactory, live_services
from hq.settings import HQSettings
from runtime.cache import CacheReader
from runtime.control import (
    CancelActor,
    Command,
    CommandResult,
    ErrorKind,
    PauseActor,
    ResumeActor,
    SetPolicy,
    StartActor,
)
from runtime.events import EventBus, EventFilter, EventType, RuntimeEvent

ERROR_STATUS = {
    ErrorKind.NOT_FOUND: status.HTTP_404_NOT_FOUND,
    ErrorKind.CONFLICT: status.HTTP_409_CONFLICT,
    ErrorKind.INVALID: 422,  # Unprocessable Content
    ErrorKind.UNAVAILABLE: status.HTTP_503_SERVICE_UNAVAILABLE,
    ErrorKind.UNSUPPORTED: status.HTTP_501_NOT_IMPLEMENTED,
}
COMMAND_ERRORS: dict[int | str, dict[str, Any]] = {
    code: {"model": CommandResult, "description": f"ok=false, error_kind={kind.value}"}
    for kind, code in ERROR_STATUS.items()
}


def create_app(services: ServicesFactory | None = None, settings: HQSettings | None = None) -> FastAPI:
    """
    `services`: an async context manager factory yielding `HQServices`, entered for the app's lifetime. Default: the
    real wiring (`live_services`) from `settings` (default: `HQSettings.from_env()`).
    """
    settings = settings or (HQSettings.from_env() if services is None else HQSettings())
    factory = services or (lambda: live_services(settings))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with factory() as hq:
            app.state.hq = hq
            try:
                yield
            finally:
                close_event_streams(app)  # end every GET /events stream before the actors stop
        app.state.hq = None

    app = FastAPI(title="SpaceTraders HQ", version="0.1.0", lifespan=lifespan,
                  description="Watch and command the fleet's actors through the dispatcher. No authentication: "
                              "bind to localhost only.")
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                           allow_headers=["*"])
    _routes(app, settings)
    return app


def close_event_streams(app: FastAPI) -> None:
    """End every open `GET /events` stream (each finishes its queued events, then the response ends). Call it when
    the server begins to shut down: servers wait for open responses before running the lifespan's shutdown."""
    hq = getattr(app.state, "hq", None)
    if hq is not None and hq.events is not None:
        hq.events.close()


def get_services(request: Request) -> HQServices:
    hq = getattr(request.app.state, "hq", None)
    if hq is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "HQ is not running")
    return hq


Services = Annotated[HQServices, Depends(get_services)]


def get_cache(hq: Services) -> CacheReader:
    if hq.cache is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no cache configured")
    return hq.cache


Cache = Annotated[CacheReader, Depends(get_cache)]


def command_response(result: CommandResult, success: int = status.HTTP_200_OK) -> JSONResponse:
    code = success if result.ok else ERROR_STATUS.get(result.error_kind, status.HTTP_400_BAD_REQUEST)
    return JSONResponse(result.model_dump(mode="json"), status_code=code)


def _routes(app: FastAPI, settings: HQSettings) -> None:

    # --- health --------------------------------------------------------------------------------------------------

    @app.get("/health", response_model=Health, tags=["status"])
    def health(hq: Services) -> Health:
        """Liveness, actor counts and the API scheduler's queue (`ApiScheduler.stats()`)."""
        actors = hq.dispatcher.actors()
        scheduler = SchedulerView(**asdict(hq.scheduler.stats())) if hq.scheduler is not None else None
        return Health(status="ok", dispatcher_actor_id=getattr(hq.dispatcher, "actor_id", None),
                      actors=ActorCounts(running=len(actors), paused=sum(1 for a in actors if a.get("paused")),
                                         by_kind=dict(Counter(a["kind"] for a in actors))),
                      scheduler=scheduler)

    # --- actors --------------------------------------------------------------------------------------------------

    @app.get("/actors", response_model=list[ActorView], tags=["actors"])
    def list_actors(hq: Services, kind: str | None = None, paused: bool | None = None) -> list[ActorView]:
        """Running top-level actors (paused ones included), live. Finished ones: GET /actors/{actor_id}."""
        states = [a for a in hq.dispatcher.actors()
                  if (kind is None or a["kind"] == kind) and (paused is None or bool(a.get("paused")) == paused)]
        return [ActorView.from_state(a) for a in states]

    @app.post("/actors", status_code=status.HTTP_201_CREATED, response_model=CommandResult, tags=["actors"],
              responses=COMMAND_ERRORS)
    async def start_actor(hq: Services, state: Annotated[dict[str, Any], Body(
            examples=[{"kind": "travel", "ship": "SHIP-1", "dest": "X1-AB12-C3"}])]) -> JSONResponse:
        """Start a top-level actor from a state as JSON; `kind` picks the actor (StartActor)."""
        return command_response(await hq.dispatcher.execute(StartActor(state=state)), status.HTTP_201_CREATED)

    @app.get("/actors/{actor_id}", response_model=ActorView, tags=["actors"])
    def get_actor(hq: Services, actor_id: str) -> ActorView:
        """One top-level actor: live if running, else as stored (finished ones too)."""
        state = hq.dispatcher.actor(actor_id)
        if state is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"unknown actor {actor_id}")
        return ActorView.from_state(state)

    @app.post("/actors/{actor_id}/pause", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
    async def pause_actor(hq: Services, actor_id: str) -> JSONResponse:
        """Pause after the step in flight (with the actors it spawned); it keeps its ships. Idempotent."""
        return command_response(await hq.dispatcher.execute(PauseActor(actor_id=actor_id)))

    @app.post("/actors/{actor_id}/resume", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
    async def resume_actor(hq: Services, actor_id: str) -> JSONResponse:
        """Undo a pause; the actor reconciles before its next step. Idempotent."""
        return command_response(await hq.dispatcher.execute(ResumeActor(actor_id=actor_id)))

    @app.post("/actors/{actor_id}/cancel", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
    async def cancel_actor(hq: Services, actor_id: str) -> JSONResponse:
        """Cancel after the step in flight (with the actors it spawned) and release its ships. Kept as history."""
        return command_response(await hq.dispatcher.execute(CancelActor(actor_id=actor_id)))

    @app.post("/commands", response_model=CommandResult, tags=["actors"], responses=COMMAND_ERRORS)
    async def run_command(hq: Services, command: Annotated[Command, Body()]) -> JSONResponse:
        """Any dispatcher command as JSON, discriminated by `type`: start, pause, resume, cancel, set_policy."""
        return command_response(await hq.dispatcher.execute(command))

    # --- events --------------------------------------------------------------------------------------------------

    @app.get("/events", response_class=StreamingResponse, tags=["events"], responses={200: {
        "content": {"text/event-stream": {}}, "description": "Server-Sent Events: snapshot, then RuntimeEvents"}})
    async def events(hq: Services,
                     kind: Annotated[list[str] | None, Query(description="actor kinds (repeatable)")] = None,
                     actor_id: Annotated[list[str] | None, Query(
                         description="actors, with the actors they spawned (repeatable)")] = None,
                     type: Annotated[list[str] | None, Query(description="event types, e.g. actor.finished")] = None,
                     include_state: bool = False, snapshot: bool = True,
                     last_event_id: Annotated[str | None, Header()] = None) -> StreamingResponse:
        """
        Actor changes as Server-Sent Events, instead of polling GET /actors. Each message has `event:` (the event
        type, e.g. `actor.step`), `id:` (`<epoch>-<seq>`, monotonic) and `data:` (one JSON object: `RuntimeEvent`;
        its whole `state` only with `include_state=true`). Types: `snapshot` (`EventsSnapshot`), `actor.started`,
        `actor.step`, `actor.paused`, `actor.resumed`, `actor.cancelled`, `actor.updated`, `actor.finished`,
        `dispatcher.job_started`, `dispatcher.ship_backoff`, `dispatcher.ship_held`, `lagged`.

        On connect: a `snapshot` of the running actors (unless `snapshot=false`); or, with a `Last-Event-ID` header
        from this process that is still in the recent history, the events missed since then. A client that falls
        behind gets `lagged` (some events were dropped) followed by a fresh `snapshot`. Idle streams get a `:`
        comment every HQ_EVENTS_HEARTBEAT seconds. Filters apply to events and snapshots alike.
        """
        bus = hq.events
        if bus is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no event bus configured")
        event_filter = EventFilter(kinds=frozenset(kind) if kind else None,
                                   actor_ids=frozenset(actor_id) if actor_id else None,
                                   types=frozenset(type) if type else None)

        def snapshot_message() -> str:
            states = [a for a in hq.dispatcher.actors()
                      if (not kind or a["kind"] in kind)
                      and (not actor_id or a["actor_id"] in actor_id or a.get("parent_id") in actor_id)]
            body = EventsSnapshot(seq=bus.seq, actors=[ActorView.from_state(a) for a in states])
            return sse_message("snapshot", body.model_dump_json(), f"{bus.epoch}-{bus.seq}")

        def event_message(event: RuntimeEvent) -> str:
            data = event.model_dump_json(exclude=None if include_state else {"state"})
            return sse_message(event.type.value, data, f"{bus.epoch}-{event.seq}")

        async def stream():
            sub = bus.subscribe(event_filter, max_queued=settings.events_queue_size, include_state=include_state)
            try:
                missed = _missed_events(bus, last_event_id)
                if missed is not None:
                    for event in missed:
                        if event_filter.matches(event):
                            yield event_message(event)
                elif snapshot:
                    yield snapshot_message()
                elif last_event_id:  # cannot catch up and no snapshot wanted: tell the client to resync
                    yield event_message(RuntimeEvent(type=EventType.LAGGED, seq=bus.seq, at=bus.now(),
                                                     detail={"dropped": None, "reason": "Last-Event-ID not found"}))
                while True:
                    try:
                        event = await asyncio.wait_for(sub.get(), settings.events_heartbeat_seconds)
                    except TimeoutError:
                        yield ": keep-alive\n\n"
                        continue
                    if event is None:  # the bus closed: shutting down
                        return
                    yield event_message(event)
                    if event.type is EventType.LAGGED and snapshot:
                        yield snapshot_message()
            finally:
                sub.close()

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    # --- dispatcher ----------------------------------------------------------------------------------------------

    @app.get("/policy", response_model=DispatcherPolicy, tags=["dispatcher"])
    def get_policy(hq: Services) -> dict[str, Any]:
        return hq.dispatcher.policy()

    @app.put("/policy", response_model=CommandResult, tags=["dispatcher"], responses=COMMAND_ERRORS)
    async def set_policy(hq: Services, policy: DispatcherPolicy) -> JSONResponse:
        """Replace the whole policy (SetPolicy): saved, then the dispatcher rescans at once."""
        return command_response(await hq.dispatcher.execute(SetPolicy(policy=policy.model_dump(mode="json"))))

    @app.get("/jobs", response_model=list[JobView], tags=["dispatcher"])
    def list_jobs(hq: Services) -> list[dict[str, str]]:
        """The job kinds a policy rule may name."""
        return hq.dispatcher.jobs()

    @app.post("/dispatcher/rescan", status_code=status.HTTP_202_ACCEPTED, response_model=Accepted,
              tags=["dispatcher"])
    def rescan(hq: Services) -> Accepted:
        """Scan the ships now instead of at the next event or rescan time (e.g. after buying a ship)."""
        hq.dispatcher.rescan()
        return Accepted()

    @app.get("/ships", response_model=list[ShipView], tags=["dispatcher"])
    def list_ships(hq: Services) -> list[ShipView]:
        """Every ship the dispatcher scanned or the cache holds: the dispatcher's view joined with the cached Ship."""
        scanned = {s["symbol"]: DispatcherShip.model_validate(s) for s in hq.dispatcher.ships()}
        cached = {c.value.symbol: c for c in hq.cache.ships()} if hq.cache is not None else {}
        return [ShipView(symbol=symbol, dispatcher=scanned.get(symbol),
                         cached=cached[symbol].value if symbol in cached else None,
                         cached_at=cached[symbol].fetched_at if symbol in cached else None)
                for symbol in sorted(scanned.keys() | cached.keys())]

    @app.get("/leases", response_model=list[LeaseView], tags=["dispatcher"])
    def list_leases(hq: Services) -> list[dict[str, Any]]:
        """Every held resource with its actor, joined with the cache's copy of the ship."""
        return hq.dispatcher.leases()

    # --- cache views ---------------------------------------------------------------------------------------------

    @app.get("/agent", response_model=AgentView, tags=["cache"])
    def get_agent(hq: Services, cache: Cache) -> AgentView:
        """Our agent as last read (at startup, or by a fetch_agent actor)."""
        cached = cache.agent(hq.agent_symbol)
        if cached is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "agent not cached yet")
        return AgentView(agent=cached.value, fetched_at=cached.fetched_at)

    @app.get("/systems/{system}/markets", response_model=list[MarketView], tags=["cache"])
    def system_markets(cache: Cache, system: str) -> list[MarketView]:
        """Every cached market of a system ([] if none is cached)."""
        views = (cache.market(symbol) for symbol in cache.markets(system))
        return [MarketView(symbol=v.market.symbol, market=v.market, fetched_at=v.fetched_at, prices_at=v.prices_at)
                for v in views if v is not None]

    @app.get("/markets/{waypoint}", response_model=MarketView, tags=["cache"])
    def get_market(cache: Cache, waypoint: str) -> MarketView:
        """A cached market, with the last known trade goods."""
        view = cache.market(waypoint)
        if view is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"market {waypoint} not cached")
        return MarketView(symbol=waypoint, market=view.market, fetched_at=view.fetched_at, prices_at=view.prices_at)

    @app.get("/goods/{good}/prices", response_model=GoodPrices, tags=["cache"])
    def good_prices(hq: Services, cache: Cache, good: str, system: str | None = None,
                    max_age_seconds: Annotated[float | None, Query(gt=0)] = None) -> GoodPrices:
        """
        Known prices of a good (optionally in `system`, seen at most `max_age_seconds` ago): where to buy (cheapest
        first, `CacheReader.cheapest`) and where to sell (highest first, `CacheReader.best_sale`).
        """
        since = None if max_age_seconds is None else hq.clock.now() - timedelta(seconds=max_age_seconds)
        return GoodPrices(good=good,
                          buy=[GoodPriceView(**asdict(p)) for p in cache.cheapest(good, system, since)],
                          sell=[GoodPriceView(**asdict(p)) for p in cache.best_sale(good, system, since)])


def sse_message(event: str, data: str, id: str | None = None) -> str:
    """One Server-Sent Events message."""
    lines = ([f"id: {id}"] if id else []) + [f"event: {event}"] + [f"data: {line}" for line in data.split("\n")]
    return "\n".join(lines) + "\n\n"


def _missed_events(bus: EventBus, last_event_id: str | None) -> list[RuntimeEvent] | None:
    """The events after a `Last-Event-ID` (`<epoch>-<seq>`), or None if there is none or it cannot be served (other
    epoch, i.e. another process; malformed; older than the bus's history)."""
    if not last_event_id:
        return None
    epoch, _, seq = last_event_id.strip().rpartition("-")
    if epoch != bus.epoch or not seq.isdigit():
        return None
    return bus.since(int(seq))
