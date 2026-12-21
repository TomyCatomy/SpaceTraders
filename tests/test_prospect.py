"""ProspectSystems: our gate, its construction and connections, the neighbours' markets; the guess and its HQ view."""
from support.hq import running_hq
from support.trade import T0, seed, world

from actors.prospect import ProspectState, ShipSpec, prospect, system_prospects, typical_prices
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

GATE, NB_GATE, FAR_GATE = "X1-TEST-G1", "X1-NB-G2", "X1-FAR-G3"
WAYPOINTS = "/systems/{}/waypoints"


def gated_world():
    """support.trade's world (COPPER: B1 exports at 50, S1 pays 120) plus a gate still being built, linked to X1-NB
    (a built gate; M1 exports COPPER, M2 imports it, 60 apart) and X1-FAR (gate unbuilt; M3 exports only IRON)."""
    server = world()
    server.add_gate(GATE, 100, 0, [NB_GATE, FAR_GATE], materials={"FAB_MATS": (1600, 1265)})
    server.add_gate(NB_GATE, 0, 0, [GATE])
    server.add_gate(FAR_GATE, 0, 0, [GATE], materials={"ADVANCED_CIRCUITRY": (400, 0)})
    for symbol, x, good, kind in [("X1-NB-M1", 10, "COPPER", "EXPORT"), ("X1-NB-M2", 70, "COPPER", "IMPORT"),
                                  ("X1-FAR-M3", 10, "IRON", "EXPORT")]:
        server.add_waypoint(symbol, x, 0)
        server.add_good(symbol, good, kind, price=40)
    return server


def home_cache(store: StateStore) -> SqlFetchCache:
    """Home prices known (as a scout would have read them); nothing of the neighbours."""
    cache = SqlFetchCache(store.engine)
    return seed(cache, world()) if not cache.reader.markets("X1-TEST") else cache


async def test_reads_the_gate_its_construction_and_the_neighbours_markets():
    server, store = gated_world(), StateStore.in_memory()
    final, _ = await run_actor(server, store, ProspectState(system="X1-TEST"), cache=home_cache)
    assert final.status is Status.DONE and final.reason is None
    assert (final.gate, final.gate_under_construction, final.connections) == (GATE, True, [NB_GATE, FAR_GATE])
    [material] = final.construction.materials
    assert (material.tradeSymbol, material.required, material.fulfilled) == ("FAB_MATS", 1600, 1265)
    assert final.neighbour_gates == {"X1-NB": False, "X1-FAR": True}
    assert final.markets_read == 5  # M1, M2, M3 and the two gates' markets
    reader = home_cache(store).reader
    assert reader.jump_gate(GATE).value.connections == [NB_GATE, FAR_GATE]
    assert reader.markets("X1-NB") == ["X1-NB-G2", "X1-NB-M1", "X1-NB-M2"]

    server.calls.clear()  # a rerun takes the static reads from the cache: only the construction is read again
    await run_actor(server, store, ProspectState(system="X1-TEST"), cache=home_cache)
    assert server.calls == [f"GET {WAYPOINTS.format('X1-TEST')}/{GATE}/construction"]


async def test_a_system_without_a_gate_stops_at_once():
    server = world()
    final, calls = await run_actor(server, StateStore.in_memory(), ProspectState(system="X1-TEST"))
    assert final.status is Status.DONE and final.reason == "X1-TEST has no jump gate" and calls == 1


async def test_the_guess_ranks_neighbours_from_listings_at_typical_prices():
    server, store = gated_world(), StateStore.in_memory()
    await run_actor(server, store, ProspectState(system="X1-TEST"), cache=home_cache)
    home, near, far = system_prospects(home_cache(store).reader, "X1-TEST", T0)
    assert (home.system, near.system, far.system) == ("X1-TEST", "X1-NB", "X1-FAR")
    assert (near.gate, near.gate_under_construction, far.gate_under_construction) == (NB_GATE, False, True)
    [route] = near.routes  # COPPER at the typical EXPORT price (B1's 50) to the typical IMPORT one (S1/S2: 110)
    assert (route.good, route.buy_market, route.sell_market, route.buy_price, route.sell_price) == (
        "COPPER", "X1-NB-M1", "X1-NB-M2", 50, 110)
    assert near.best_profit_per_hour == route.profit_per_hour > 0 and home.best_profit_per_hour > 0
    assert (far.routes, far.best_profit_per_hour) == ([], 0)  # IRON: no typical price known
    assert (far.listings, far.priced) == (3, 2)  # FUEL at G3 and M3 (typical price known), IRON at M3 (none)


def test_a_slower_ship_earns_less_per_hour_on_the_same_listings():
    typical = {("COPPER", "EXPORT"): (50, 45, 10), ("COPPER", "IMPORT"): (130, 120, 10)}
    listings = {"X1-NB-M1": [("COPPER", "EXPORT")], "X1-NB-M2": [("COPPER", "IMPORT")]}
    coords = {"X1-NB-M1": (0, 0), "X1-NB-M2": (200, 0)}
    fast, slow = (prospect("X1-NB", listings, coords, typical, T0, ShipSpec(speed=s)) for s in (30, 10))
    assert fast.best_profit_per_hour > slow.best_profit_per_hour > 0
    assert typical_prices([]) == {}


async def test_prospect_is_crash_safe():
    report = await assert_crash_safe(gated_world, lambda: ProspectState(system="X1-TEST"), cache=home_cache)
    assert report.scenarios == report.expected_scenarios
    assert report.reference_calls > 5


async def test_hq_serves_the_prospects():
    async with running_hq(server=gated_world()) as hq:
        seed(hq.cache, world())
        hq.supervisor.add(ProspectState(system="X1-TEST"))
        await hq.settle()
        body = (await hq.http.get("/systems/X1-TEST/prospects", params={"speed": 30})).json()
        assert [p["system"] for p in body] == ["X1-TEST", "X1-NB", "X1-FAR"]
        assert body[1]["routes"][0]["good"] == "COPPER" and body[2]["gate_under_construction"] is True
