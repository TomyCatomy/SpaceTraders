"""The game's supply chain: which imports make each export (global, cached for a day)."""
from datetime import timedelta
from typing import Any

from fastapi import APIRouter

from actors.fetch import FetchSupplyChainState
from hq.deps import Services
from hq.errors import HQError
from runtime.state import Status

router = APIRouter(tags=["cache"])
MAX_AGE = timedelta(hours=24)


@router.get("/supply-chain")
async def supply_chain(hq: Services, good: str | None = None, cached: bool = False) -> dict[str, Any]:
    """`exportToImportMap` (export good -> the imports that make it) and `fetched_at`. With `good`: `imports` (what
    makes it) and `feeds` (the exports it is an input of). Read from the cache when under a day old, else fetched;
    with `cached`: only from the cache, of any age (404 `not_cached` if never read)."""
    chain, at = _cached(hq) if cached else await _read(hq)
    if good is None:
        return {"fetched_at": at, "exportToImportMap": chain.exportToImportMap}
    return {"good": good, "imports": chain.inputs(good), "feeds": chain.outputs(good), "fetched_at": at}


def _cached(hq: Services):
    hit = hq.cache.supply_chain() if hq.cache is not None else None
    if hit is None:
        raise HQError(404, "the supply chain was never read", "not_cached")
    return hit.value, hit.fetched_at


async def _read(hq: Services):
    hit = hq.cache.supply_chain() if hq.cache is not None else None
    if hit is not None and hq.clock.now() - hit.fetched_at <= MAX_AGE:
        return hit.value, hit.fetched_at
    state = await hq.dispatcher.read(FetchSupplyChainState(max_age=MAX_AGE))
    if state.status is not Status.DONE:
        raise HQError(502, f"the supply chain could not be read: {state.last_error}", "supply_chain_unavailable")
    return state.result, state.fetched_at
