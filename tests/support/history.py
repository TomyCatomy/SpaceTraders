"""An `HqClient` over HQ's ledger and price routes on a cache, and a cache holding given movements and prices."""
from types import SimpleNamespace

import httpx
from fastapi import FastAPI

from hq import errors
from hq.deps import get_cache, get_services
from hq.routes import game, ledger, supply_chain
from runtime.cache import SqlFetchCache
from scripts.startup.api import HqClient
from support.cache import new_cache
from support.startup_obs import NOW


def hq_over(cache: SqlFetchCache) -> HqClient:
    app = FastAPI()
    errors.install(app)
    app.include_router(ledger.router)
    app.include_router(game.router)
    app.include_router(supply_chain.router)
    services = SimpleNamespace(clock=SimpleNamespace(now=lambda: NOW), cache=cache.reader)
    app.dependency_overrides[get_services] = lambda: services
    app.dependency_overrides[get_cache] = lambda: cache.reader
    return HqClient("http://hq", httpx.ASGITransport(app=app))


def ledger_cache(entries) -> SqlFetchCache:
    cache = new_cache()
    rows = [{**e.model_dump(exclude={"id"}), "key": str(n)} for n, e in enumerate(entries)]
    if rows:
        cache.note_ledger(rows, NOW)
    return cache
