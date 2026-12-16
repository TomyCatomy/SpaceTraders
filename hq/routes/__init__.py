"""The HQ routes, one APIRouter per group; `create_app` includes every router in ROUTERS."""
from hq.routes import (
    actors,
    automation,
    budget,
    cache,
    construction,
    events,
    explore,
    extraction,
    fleet,
    health,
    ledger,
    operation_lifecycle,
    operation_ships,
    operation_sites,
    operations,
    opportunities,
    orders,
    overview,
    prospects,
    requests,
    scouting,
    shipyards,
    stalled,
)

# stalled before actors: `/actors/stalled` must match before `/actors/{actor_id}`.
ROUTERS = [health.router, stalled.router, actors.router, events.router, automation.router,
           operations.router, operation_lifecycle.router, operation_ships.router, operation_sites.router,
           fleet.router, overview.router, budget.router, orders.router, cache.router, ledger.router, shipyards.router,
           prospects.router, opportunities.router,
           scouting.router, explore.router, requests.router, construction.router,
           extraction.router]
