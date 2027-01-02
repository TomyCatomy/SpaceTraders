"""Business opportunities across every known system, from the cache (actors/prospect/opportunities/): trade routes
within and between systems, extraction sites, ship prices per yard, and all of them in one ranked list."""
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from actors.prospect.opportunities import (
    DEFAULT_MAX_JUMPS,
    OUTLIER_FACTOR,
    ExtractionList,
    NoShipPosition,
    Prospecting,
    ProspectList,
    ShipList,
    TradeList,
    UnknownShip,
    fleet_spec,
    trade_prospects,
)
from actors.prospect.score import ShipSpec
from hq.deps import Cache, RunningActors, Services
from hq.errors import HQError

router = APIRouter(tags=["prospects"])

Limit = Annotated[int, Query(ge=1, le=1000)]
Factor = Annotated[float, Query(gt=1)]
ShipArg = Annotated[str | None, Query(description="a cached ship of ours: add the trip from its position to each "
                                                  "route's buy market (reach_*, first_cycle_per_hour)")]
Rank = Annotated[Literal["cycle", "first_cycle"], Query(description="first_cycle: by the first cycle from `ship`")]


def _reached(call):
    """`call()`, an unknown ship as 404 and one without a cached position as 422."""
    try:
        return call()
    except UnknownShip as e:
        raise HQError(404, str(e), "unknown_ship") from e
    except NoShipPosition as e:
        raise HQError(422, str(e), "no_position") from e


def _ship_rank(ship: str | None, rank: str) -> None:
    if rank == "first_cycle" and ship is None:
        raise HQError(422, "rank=first_cycle needs a ship", "bad_params")


def prospecting(hq: Services, cache: Cache, actors: RunningActors,
                max_age: Annotated[float | None, Query(gt=0, description="seconds; older prices are left out")] = None,
                speed: Annotated[int | None, Query(gt=0)] = None, cargo: Annotated[int | None, Query(gt=0)] = None,
                fuel_capacity: Annotated[int | None, Query(ge=0)] = None,
                cooldown: Annotated[int | None, Query(ge=0, description="seconds per jump (default: observed)")] = None,
                max_jumps: Annotated[int, Query(ge=1, le=4)] = DEFAULT_MAX_JUMPS) -> Prospecting:
    """The views' shared assumptions: the trade ship is our fleet's most common trader (else a light shuttle), with
    `speed`, `cargo`, `fuel_capacity` given here over it."""
    ship, ship_from = fleet_spec(cache)
    overrides = {k: v for k, v in (("speed", speed), ("cargo", cargo), ("fuel_capacity", fuel_capacity))
                 if v is not None}
    return Prospecting(cache, hq.clock.now(), ship.model_copy(update=overrides), ship_from=ship_from,
                       max_age=None if max_age is None else timedelta(seconds=max_age), cooldown=cooldown,
                       max_jumps=max_jumps, actors=actors)


View = Annotated[Prospecting, Depends(prospecting)]


@router.get("/prospects", response_model=ProspectList)
def all_prospects(view: View, system: str | None = None,
                  kind: Literal["trade", "extraction", "ships"] | None = None, limit: Limit = 20,
                  factor: Factor = OUTLIER_FACTOR, ship: ShipArg = None, rank: Rank = "cycle") -> ProspectList:
    """The top `limit` opportunities of every kind in one list: trade routes and extraction sites (per drone) by
    estimated credits per hour, then ship types whose dearest yard asks more than `factor` x the cheapest, by the
    saving at the cheapest yard (`credits_per_trip`). Each with its systems, a one-line description and the age of
    the oldest price used; `assumptions` says what the estimates assume. With `ship`, trade entries carry
    `first_cycle_per_hour`; `rank=first_cycle` orders rates by it."""
    _ship_rank(ship, rank)
    return _reached(lambda: view.all(system, kind, limit, factor, ship, rank))


@router.get("/prospects/trade", response_model=TradeList)
def trade_routes(view: View, system: str | None = None, kind: Literal["intra", "inter"] | None = None,
                    limit: Limit = 50, ship: ShipArg = None, rank: Rank = "cycle") -> TradeList:
    """Trade routes within each known system and between systems linked by built gates (paths of up to `max_jumps`
    jumps), net of ANTIMATTER at the cached jump prices and with each jump's `cooldown` counted as time, sized by the
    markets' trade volumes and moved by our own price impact as the trade planner models it. Best per hour first;
    `system`: routes buying or selling there. With `ship` (cached; 404 if unknown, 422 if its position is not
    cached) each route has `reach_seconds` / `reach_cost` (the ship's own trip to the buy market) and
    `first_cycle_per_hour`; `rank=first_cycle` orders by that instead of the repeating `credits_per_hour`."""
    _ship_rank(ship, rank)
    return _reached(lambda: view.trade(system, kind, limit, ship, rank))


@router.get("/prospects/extraction", response_model=ExtractionList)
def extraction_prospects(view: View, system: str | None = None, kind: Literal["MINE", "SIPHON"] | None = None,
                         limit: Limit = 50) -> ExtractionList:
    """Asteroids (MINE) and gas giants (SIPHON) of every known system: net value per unit (asteroids from valid
    surveys, else `value_known` false), the markets at or near the spot with their prices and trade volumes, one
    drone's credits per hour hauled and sold on the spot (its rate measured by our extraction there where one runs),
    and the nearest seller of a mining / siphon drone with the payback time. Best per drone first."""
    return view.extraction(system, kind, limit)


@router.get("/prospects/ships", response_model=ShipList)
def ship_prospects(view: View, system: str | None = None, kind: str | None = None,
                   factor: Factor = OUTLIER_FACTOR) -> ShipList:
    """Per ship type (`kind`: one type): its last known price at every yard, the cheapest, the median, and the
    outliers (over `factor` x the median, or under the median / `factor`); widest spread first. `system`: the types
    sold there."""
    return view.ships(system, kind, factor)


@router.get("/systems/{system}/trade-rate")
async def trade_rate(hq: Services, cache: Cache, system: str, speed: Annotated[int, Query(gt=0)],
                     cargo: Annotated[int, Query(gt=0)], fuel_capacity: Annotated[int, Query(ge=0)],
                     max_age: Annotated[float, Query(gt=0)] = 3600) -> dict[str, float]:
    """The credits per hour of the best route within `system` for a ship of this spec, from prices at most `max_age`
    seconds old, moved by our trades and the running top-level trade actors' plans; 0: no route pays."""
    routes = trade_prospects(cache, hq.clock.now(), ShipSpec(speed=speed, cargo=cargo, fuel_capacity=fuel_capacity),
                             system=system, max_age=timedelta(seconds=max_age), kind="intra", links=[],
                             running=hq.dispatcher.running_states())
    return {"credits_per_hour": routes[0].credits_per_hour if routes else 0.0}
