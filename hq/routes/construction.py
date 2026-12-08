"""A construction site's progress (our jump gate), as last seen: a fresh read or a supply response (BuildGate)."""
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from hq.deps import Cache

router = APIRouter(tags=["cache"])


class MaterialView(BaseModel):
    good: str
    required: int
    fulfilled: int
    remaining: int


class ConstructionView(BaseModel):
    symbol: str
    is_complete: bool
    materials: list[MaterialView]
    fetched_at: datetime  # when it was seen; other agents may have supplied it since


@router.get("/systems/{system}/waypoints/{waypoint}/construction", response_model=ConstructionView)
def construction(cache: Cache, system: str, waypoint: str) -> ConstructionView:
    """What the site still needs, from the cache (kept current by every BuildGate round, supply and prospect run;
    a `prospect` or `gate` actor reads it fresh). 404 if it was never seen."""
    cached = cache.construction(waypoint)
    if cached is None or not waypoint.startswith(f"{system}-"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"construction of {waypoint} not cached")
    site = cached.value
    materials = [MaterialView(good=m.tradeSymbol, required=m.required, fulfilled=m.fulfilled,
                              remaining=max(0, m.required - m.fulfilled)) for m in site.materials]
    return ConstructionView(symbol=site.symbol, is_complete=site.isComplete, materials=materials,
                            fetched_at=cached.fetched_at)
