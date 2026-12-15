"""HQ's opportunity routes over the cache: /prospects (every kind, ranked), /prospects/trade, /prospects/extraction,
/prospects/ships."""
from support.extraction import B1 as EB1
from support.extraction import GAS, seed
from support.hq import running_hq
from support.jump import A1, B1, HOME, M1, NB, seed_gates
from support.prospects import cache_ship, store_yard, trade_world
from support.sell_here import GM, sell_here_world


async def test_hq_serves_trade_routes_within_and_between_systems():
    async with running_hq(server=trade_world()) as hq:
        assert (await hq.http.get("/prospects/trade")).json()["routes"] == []  # nothing cached yet
        seed_gates(hq.cache, hq.server)
        body = (await hq.http.get("/prospects/trade", params={"speed": 30})).json()
        assumed = body["assumptions"]
        assert (assumed["ship_from"], assumed["ship"], assumed["jump_cooldown"]) == (
            "SHIP-1", {"speed": 30, "cargo": 40, "fuel_capacity": 400}, 600)  # our ship's hold and tank, speed given
        routes = {(r["plan"]["good"], r["kind"]): r for r in body["routes"]}
        assert set(routes) == {("FOOD", "intra"), ("COPPER", "inter"), ("IRON", "inter")}
        copper = routes[("COPPER", "inter")]
        assert (copper["buy_system"], copper["sell_system"], copper["plan"]["jump_costs"]) == (HOME, NB, [0, 5_000])
        inter = (await hq.http.get("/prospects/trade", params={"kind": "inter", "system": NB, "limit": 1})).json()
        assert [r["kind"] for r in inter["routes"]] == ["inter"]
        assert (await hq.http.get("/prospects/trade", params={"kind": "sideways"})).status_code == 422
        old = (await hq.http.get("/prospects/trade", params={"max_age": 1})).json()
        assert old["assumptions"]["max_age_seconds"] == 1


async def test_hq_ranks_every_kind_in_one_list():
    async with running_hq(server=trade_world()) as hq:
        seed_gates(hq.cache, hq.server)
        store_yard(hq.cache, M1, {"SHIP_PROBE": 216_000})
        store_yard(hq.cache, B1, {"SHIP_PROBE": 21_000})
        body = (await hq.http.get("/prospects")).json()
        kinds = [o["kind"] for o in body["opportunities"]]
        assert kinds[0] == "trade" and kinds[-1] == "ships" and body["opportunities"][0]["ref"] == f"FOOD {A1}->{B1}"
        assert all(o["data_age_seconds"] is not None for o in body["opportunities"])
        ships = (await hq.http.get("/prospects", params={"kind": "ships"})).json()["opportunities"]
        assert [o["ref"] for o in ships] == ["SHIP_PROBE"]
        types = (await hq.http.get("/prospects/ships", params={"factor": 2})).json()
        probe = types["ship_types"][0]
        assert (types["outlier_factor"], probe["cheapest"]["price"], probe["outliers"]) == (2, 21_000, 1)
        assert [y["outlier"] for y in probe["yards"]] == ["low", None]  # under the median (118,500) / 2
        assert (await hq.http.get("/prospects/ships", params={"factor": 1})).status_code == 422


async def test_hq_serves_extraction_sites_with_their_spot_markets():
    async with running_hq(server=sell_here_world()) as hq:
        seed(hq.cache, hq.server)
        store_yard(hq.cache, EB1, {"SHIP_SIPHON_DRONE": 30_000})
        body = (await hq.http.get("/prospects/extraction", params={"kind": "SIPHON"})).json()
        gas = next(s for s in body["sites"] if s["waypoint"] == GAS)
        assert gas["markets_here"][0]["market"] == GM and gas["markets_here"][0]["distance"] == 0
        assert gas["drone"]["price"] == 30_000 and gas["here_credits_per_hour"] > 0
        assert {s["mode"] for s in body["sites"]} == {"SIPHON"}
        every = (await hq.http.get("/prospects/extraction")).json()["sites"]
        assert {s["mode"] for s in every} == {"SIPHON", "MINE"}


async def test_hq_prospects_from_a_ship_add_the_reach_and_can_rank_by_the_first_cycle():
    async with running_hq(server=trade_world()) as hq:
        seed_gates(hq.cache, hq.server)
        cache_ship(hq.cache, hq.server, "SHIP-1")
        plain = (await hq.http.get("/prospects/trade")).json()["routes"]
        assert all(r["reach_seconds"] is None and r["first_cycle_per_hour"] is None for r in plain)
        routes = (await hq.http.get("/prospects/trade", params={"ship": "SHIP-1"})).json()["routes"]
        food = next(r for r in routes if r["plan"]["good"] == "FOOD")
        assert (food["reach_seconds"], food["reach_cost"]) == (0, 0) and food["first_cycle_per_hour"] > 0
        first = (await hq.http.get("/prospects/trade", params={"ship": "SHIP-1", "rank": "first_cycle"})).json()
        rates = [r["first_cycle_per_hour"] for r in first["routes"]]
        assert rates == sorted(rates, reverse=True)
        every = (await hq.http.get("/prospects", params={"ship": "SHIP-1", "rank": "first_cycle"})).json()
        assert every["opportunities"][0]["first_cycle_per_hour"] == rates[0]


async def test_hq_prospects_reject_an_unknown_or_unplaced_ship():
    async with running_hq(server=trade_world()) as hq:
        seed_gates(hq.cache, hq.server)
        assert (await hq.http.get("/prospects/trade", params={"ship": "NOPE-1"})).status_code == 404
        assert (await hq.http.get("/prospects", params={"ship": "NOPE-1"})).status_code == 404
        hq.server.add_waypoint("X1-LOST-Z9", 0, 0)
        hq.server.add_ship("LOST-1", "X1-LOST-Z9")  # cached, but its system's waypoints never were
        cache_ship(hq.cache, hq.server, "LOST-1")
        lost = await hq.http.get("/prospects/trade", params={"ship": "LOST-1"})
        assert lost.status_code == 422 and "not cached" in lost.json()["detail"]
        assert (await hq.http.get("/prospects/trade", params={"rank": "first_cycle"})).status_code == 422
