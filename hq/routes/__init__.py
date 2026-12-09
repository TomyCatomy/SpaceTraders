"""The HQ routes, one APIRouter per group; `create_app` includes every router in ROUTERS."""
from hq.routes import (
    actors,
    cache,
    construction,
    dispatcher,
    events,
    extraction,
    extractions,
    health,
    orders,
    pools,
    prospects,
    requests,
    scouting,
    shipyards,
)

ROUTERS = [health.router, actors.router, events.router, dispatcher.router, orders.router, pools.router, cache.router,
           shipyards.router, prospects.router, scouting.router, requests.router, construction.router, extraction.router,
           extractions.router]
