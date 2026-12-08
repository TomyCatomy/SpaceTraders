"""Prospects of the systems our jump gate reaches (actors/prospect/): a guess from listings, for ranking."""
from typing import Annotated

from fastapi import APIRouter, Query

from actors.prospect import ShipSpec, SystemProspect, system_prospects
from hq.deps import Cache, Services

router = APIRouter()


@router.get("/systems/{system}/prospects", response_model=list[SystemProspect], tags=["cache"])
def prospects(hq: Services, cache: Cache, system: str, speed: Annotated[int, Query(gt=0)] = 15,
              cargo: Annotated[int, Query(gt=0)] = 40,
              fuel_capacity: Annotated[int, Query(ge=0)] = 300) -> list[SystemProspect]:
    """`system` first, then the systems its gate connects to, best first: the best trade routes a ship of this spec
    might find there, from the markets' listings priced at the typical prices we know (run a `prospect` actor first
    to read the neighbours). A guess for ranking, not a rate."""
    return system_prospects(cache, system, hq.clock.now(), ShipSpec(speed=speed, cargo=cargo,
                                                                        fuel_capacity=fuel_capacity))
