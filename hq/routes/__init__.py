"""The HQ routes, one APIRouter per group; `create_app` includes every router in ROUTERS."""
from hq.routes import (
    actors,
    cache,
    construction,
    dispatcher,
    events,
    explore,
    extraction,
    extractions,
    fleet,
    health,
    operation_lifecycle,
    operation_ships,
    operation_sites,
    operations,
    opportunities,
    orders,
    overview,
    pools,
    prospects,
    requests,
    scouting,
    shipyards,
    stalled,
)

# stalled before actors: `/actors/stalled` must match before `/actors/{actor_id}`.
ROUTERS = [health.router, stalled.router, actors.router, events.router, dispatcher.router, operations.router,
           operation_lifecycle.router, operation_ships.router, operation_sites.router,
           fleet.router, overview.router, orders.router, pools.router, cache.router, shipyards.router,
           prospects.router, opportunities.router,
           scouting.router, explore.router, requests.router, construction.router,
           extraction.router, extractions.router]
