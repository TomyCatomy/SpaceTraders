"""Prospects of the systems our jump gate reaches (actors/prospect/): a guess from listings, for ranking; the gate's
connections with their jump costs (actors/jump/)."""
from typing import Annotated

from fastapi import APIRouter, Query

from actors.jump import DEFAULT_JUMP_COOLDOWN, GateView, gate_view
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


@router.get("/systems/{system}/jump-gate", response_model=GateView, tags=["cache"])
def jump_gate(cache: Cache, system: str,
              cooldown: Annotated[int, Query(ge=0)] = DEFAULT_JUMP_COOLDOWN) -> GateView:
    """The system's gate as the cache knows it: built or not, and each connection with whether its gate is built and
    what a jump there and back costs (the cached ANTIMATTER price at each gate, else DEFAULT_ANTIMATTER_PRICE;
    `price_known` says which). `cooldown`: the seconds assumed per jump (not measured live yet). Run a `prospect`
    actor first to read the gate and its neighbours."""
    return gate_view(cache, system, cooldown)
