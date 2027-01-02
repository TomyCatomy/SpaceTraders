"""Opportunities across every known system, from the cache: trade routes within and between systems, extraction
sites with their spot markets and drones, ship price outliers, and the one ranked list."""
from datetime import timedelta

from support.extraction import B1 as EB1
from support.extraction import GAS, T0, seed
from support.jump import A1, B1, HOME, M1, M2, NB, seed_gates
from support.prospects import store_yard, trade_world
from support.sell_here import GAS2, GM, sell_here_world

from actors.extraction import ExtractionState, Hauler, SiteSpec
from actors.jump import JumpLink, multi_jump_links
from actors.prospect import Prospecting, ShipSpec
from actors.prospect.opportunities import extraction_prospects, measured_rates, ship_prospects, trade_prospects
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

SHIP = ShipSpec(speed=30, cargo=40, fuel_capacity=400)
PROBES = [("X1-AA", 21_000), ("X1-BB", 25_000), ("X1-CC", 34_000), ("X1-DD", 216_000), ("X1-EE", 237_000)]


def gate_reader(antimatter: int = 5_000):
    return seed_gates(SqlFetchCache(StateStore.in_memory().engine), trade_world(antimatter)).reader


def routes_of(found):
    return {(t.plan.good, t.plan.buy_market, t.plan.sell_market): t for t in found}


def test_routes_within_and_between_systems_are_ranked_net_of_the_jump():
    found = trade_prospects(gate_reader(), T0, SHIP)
    routes = routes_of(found)
    assert set(routes) == {("FOOD", A1, B1), ("COPPER", B1, M1), ("IRON", M2, A1)}
    assert [t.credits_per_hour for t in found] == sorted((t.credits_per_hour for t in found), reverse=True)
    food, copper = routes[("FOOD", A1, B1)], routes[("COPPER", B1, M1)]
    assert (food.kind, food.jumps, food.plan.jump_cost) == ("intra", 0, 0)
    assert (copper.kind, copper.buy_system, copper.sell_system, copper.jumps) == ("inter", HOME, NB, 1)
    gross = copper.plan.revenue - copper.plan.cost - copper.plan.fuel_cost
    assert copper.plan.jump_costs == (0, 5_000) and copper.leg_profit == gross - 5_000
    assert copper.credits_per_trip == copper.leg_profit - copper.return_cost  # the way back pays its jump too
    assert copper.plan.units == 30  # 3 transactions of the markets' trade volume (10)
    assert copper.data_age_seconds == 0 and "1 jump (5000 ANTIMATTER)" in copper.description


def test_a_dear_jump_drops_the_routes_it_no_longer_pays_for_and_filters_apply():
    cheap = routes_of(trade_prospects(gate_reader(), T0, SHIP))
    dearer = routes_of(trade_prospects(gate_reader(antimatter=9_000), T0, SHIP))
    assert dearer[("COPPER", B1, M1)].leg_profit == cheap[("COPPER", B1, M1)].leg_profit - 4_000
    assert dearer[("COPPER", B1, M1)].return_cost == cheap[("COPPER", B1, M1)].return_cost  # bought at the far gate
    dear = routes_of(trade_prospects(gate_reader(antimatter=13_000), T0, SHIP))
    assert ("COPPER", B1, M1) not in dear  # about 12,500 gross: the jump from our gate eats it
    iron, iron_cheap = dear[("IRON", M2, A1)], cheap[("IRON", M2, A1)]
    assert iron.plan == iron_cheap.plan  # the jump out is priced at the far gate (default); our gate's price only
    assert iron.return_cost == iron_cheap.return_cost + 8_000  # shows in the jump back, home
    reader = gate_reader()
    assert {t.kind for t in trade_prospects(reader, T0, SHIP, kind="inter")} == {"inter"}
    assert {t.plan.good for t in trade_prospects(reader, T0, SHIP, system=NB)} == {"COPPER", "IRON"}
    assert trade_prospects(reader, T0 + timedelta(hours=2), SHIP, max_age=timedelta(hours=1)) == []


def test_without_a_known_gate_link_no_route_joins_two_systems():
    found = trade_prospects(gate_reader(), T0, SHIP, links=[])
    assert set(routes_of(found)) == {("FOOD", A1, B1)}


def test_paths_of_two_jumps_join_systems_no_link_joins():
    links = [JumpLink(origin="X1-A-G", dest="X1-B-G", antimatter=100, cooldown=10),
             JumpLink(origin="X1-B-G", dest="X1-C-G", antimatter=200, cooldown=20),
             JumpLink(origin="X1-C-G", dest="X1-B-G", antimatter=300, cooldown=30)]
    joined = {link.systems: link for link in multi_jump_links(links)}
    assert set(joined) == {("X1-A", "X1-B"), ("X1-B", "X1-C"), ("X1-C", "X1-B"), ("X1-A", "X1-C")}
    two = joined[("X1-A", "X1-C")]
    assert (two.origin, two.dest, two.antimatter, two.cooldown, two.jumps) == ("X1-A-G", "X1-C-G", 300, 30, 2)
    assert len(multi_jump_links(links, max_jumps=1)) == 3


def extraction_reader():
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), sell_here_world())
    store_yard(cache, EB1, {"SHIP_SIPHON_DRONE": 30_000})
    return cache.reader


def test_a_gas_giant_with_a_market_on_the_spot_shows_sell_here_and_its_volume():
    sites = {p.waypoint: p for p in extraction_prospects(extraction_reader(), T0, Hauler(10, 40))}
    gas, far = sites[GAS], sites[GAS2]
    assert [(s.market, s.distance) for s in gas.markets_here] == [(GM, 0.0)]
    assert [(g.good, g.sell_price, g.trade_volume) for g in gas.markets_here[0].goods] == [
        ("HYDROCARBON", 45, 10), ("LIQUID_HYDROGEN", 35, 10)]
    assert gas.here_values == {"HYDROCARBON": 45.0, "LIQUID_HYDROGEN": 35.0}
    assert gas.here_credits_per_hour > 0 and far.here_credits_per_hour is None and far.markets_here == []
    assert gas.best_credits_per_hour > far.best_credits_per_hour and "market here: X1-TEST-GM" in gas.description
    assert (gas.drone.shipyard, gas.drone.price, gas.rate_source) == (EB1, 30_000, "default")
    assert gas.payback_hours == round(30_000 / gas.best_credits_per_hour, 1)
    unsurveyed = [p for p in sites.values() if p.mode == "MINE"]
    assert unsurveyed and all(not p.value_known and p.best_credits_per_hour is None for p in unsurveyed)
    assert list(sites)[:2] == [GAS, GAS2]  # rates first, unknown values last


def test_measured_rates_of_our_extraction_replace_the_default():
    state = ExtractionState(sites=[SiteSpec(waypoint=GAS, mode="SIPHON", extractors=["D1"])],
                            rates={"D1": [[10.0, 100.0]]})
    measured = measured_rates([state.model_dump(mode="json")])
    assert measured == {GAS: 0.1}
    sites = {p.waypoint: p for p in extraction_prospects(extraction_reader(), T0, Hauler(10, 40), mode="SIPHON",
                                                         measured=measured)}
    assert (sites[GAS].rate_source, sites[GAS].units_per_hour) == ("measured", 360.0)
    assert sites[GAS2].rate_source == "default"


def yards_cache():
    cache = SqlFetchCache(StateStore.in_memory().engine)
    for i, (system, price) in enumerate(PROBES):
        store_yard(cache, f"{system}-Y1", {"SHIP_PROBE": price, "SHIP_MINING_DRONE": 40_000 + i})
    return cache


def test_ship_price_outliers_are_flagged_against_the_median():
    types = {t.ship_type: t for t in ship_prospects(yards_cache().reader, T0)}
    probe = types["SHIP_PROBE"]
    assert [(y.price, y.outlier) for y in probe.yards] == [
        (21_000, None), (25_000, None), (34_000, None), (216_000, "high"), (237_000, "high")]
    assert (probe.cheapest.shipyard, probe.median, probe.outliers) == ("X1-AA-Y1", 34_000, 2)
    assert types["SHIP_MINING_DRONE"].outliers == 0
    assert list(types) == ["SHIP_PROBE", "SHIP_MINING_DRONE"]  # widest spread first
    two = ship_prospects(yards_cache().reader, T0, ship_type="SHIP_PROBE", system="X1-DD")
    assert [t.ship_type for t in two] == ["SHIP_PROBE"] and len(two[0].yards) == 5


def test_one_ranked_list_of_every_kind():
    cache = seed_gates(SqlFetchCache(StateStore.in_memory().engine), trade_world())
    store_yard(cache, "X1-NB-M1", {"SHIP_PROBE": 216_000})
    store_yard(cache, "X1-TEST-B1", {"SHIP_PROBE": 21_000})
    view = Prospecting(cache.reader, T0, SHIP)
    found = view.all().opportunities
    assert [o.kind for o in found] == ["trade", "trade", "trade", "ships"]
    assert found[0].ref == f"FOOD {A1}->{B1}" and found[-1].credits_per_trip == round(118_500 - 21_000)
    assert [o.kind for o in view.all(kind="ships").opportunities] == ["ships"]
    assert len(view.all(limit=2).opportunities) == 2
