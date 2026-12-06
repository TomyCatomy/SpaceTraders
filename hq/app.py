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
"""
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from actors.dispatcher import DispatcherPolicy
from hq.schemas import (
    Accepted,
    ActorCounts,
    ActorView,
    AgentView,
    DispatcherShip,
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
            yield
        app.state.hq = None

    app = FastAPI(title="SpaceTraders HQ", version="0.1.0", lifespan=lifespan,
                  description="Watch and command the fleet's actors through the dispatcher. No authentication: "
                              "bind to localhost only.")
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"],
                           allow_headers=["*"])
    _routes(app)
    return app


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


def _routes(app: FastAPI) -> None:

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
