"""HQ shipyard views: cached shipyards and the known prices of a ship type."""
from support.buy_ships import HAULER, MINER, SYSTEM, Y1, Y2, _fetch, world
from support.hq import running_hq

from actors.fetch import FetchShipyardState


async def test_shipyards_and_ship_prices_from_the_cache():
    async with running_hq() as hq:
        yards = world()
        yards.ships["SHIP-2"].location = Y1
        await _fetch(yards, hq.cache, FetchShipyardState(system=SYSTEM, waypoint=Y1))  # priced: a ship is there
        await _fetch(yards, hq.cache, FetchShipyardState(system=SYSTEM, waypoint=Y2))  # ship types only

        listed = (await hq.http.get(f"/systems/{SYSTEM}/shipyards")).json()
        assert [s["symbol"] for s in listed] == [Y1, Y2]
        assert listed[1]["prices_at"] is None and listed[1]["shipyard"]["ships"] is None
        one = (await hq.http.get(f"/shipyards/{Y1}")).json()
        assert [(s["type"], s["purchasePrice"]) for s in one["shipyard"]["ships"]][0] == (MINER, 40_000)
        assert (await hq.http.get("/shipyards/X1-NONE-Z9")).status_code == 404

        prices = (await hq.http.get(f"/ship-types/{MINER}/prices", params={"system": SYSTEM})).json()
        assert [(p["shipyard"], p["purchase_price"]) for p in prices] == [(Y1, 40_000)]  # Y2 never priced
        assert (await hq.http.get(f"/ship-types/{HAULER}/prices")).json() == []
        stale = await hq.http.get(f"/ship-types/{MINER}/prices", params={"max_age_seconds": 0})
        assert stale.status_code == 422
