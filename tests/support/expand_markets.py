"""A rich neighbour for the expand script tests, and what a startup run leaves in HQ."""
import httpx

from support.expand import world
from support.explore import A, H, market
from support.hq import on_loop

SHUTTLE = dict(role="TRANSPORT", frame="FRAME_SHUTTLE", reactor="REACTOR_CHEMICAL_I",
               engine="ENGINE_IMPULSE_DRIVE_I", speed=10, fuel_capacity=400, cargo_capacity=40, mounts=(),
               modules=())


def rich_neighbour():
    """H sells shuttles (a probe is there to show the price); A, one jump away, has a route that pays well."""
    server = world()
    server.add_shipyard(market(H), "SHIP_LIGHT_SHUTTLE", price=110_000, **SHUTTLE)
    server.add_waypoint(f"{A}-BUY", 10, 0)
    server.add_waypoint(f"{A}-SELL", 20, 0)
    server.add_good(f"{A}-BUY", "COPPER", "EXPORT", price=100, volume=20)
    server.add_good(f"{A}-SELL", "COPPER", "IMPORT", price=3_100, volume=20, sell=3_000)
    server.add_ship("TESTER-Y", market(H), status="DOCKED", fuel=0, fuel_capacity=0, cargo_capacity=0,
                    frame="FRAME_PROBE", role="SATELLITE")
    return server


def serving(store):
    """What a startup run leaves in HQ: the yard's price in the cache, and a ship fund nothing will spend."""
    async def start(url: str) -> None:
        with on_loop():
            async with httpx.AsyncClient(base_url=url, timeout=60) as http:
                await http.post("/actors", json={"kind": "fetch_shipyard", "system": H, "waypoint": market(H)})
                await http.put("/budget/budgets/ships", json={"target": 1_900_000, "routes": [{"kind": "SHIP"}]})
    return start
