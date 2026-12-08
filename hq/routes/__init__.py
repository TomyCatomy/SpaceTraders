"""The HQ routes, one APIRouter per group; `create_app` includes every router in ROUTERS."""
from hq.routes import (
                       actors,
                       cache,
                       construction,
                       dispatcher,
                       events,
                       extraction,
                       health,
                       pools,
                       prospects,
                       requests,
                       shipyards,
)

ROUTERS = [health.router, actors.router, events.router, dispatcher.router, pools.router, cache.router,
           shipyards.router, prospects.router, requests.router, construction.router, extraction.router]
