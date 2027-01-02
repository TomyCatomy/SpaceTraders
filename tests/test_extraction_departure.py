"""Extraction: measured yield rates, when a transport leaves for a site, what a site keeps, transports needed."""
from datetime import timedelta

from support.extraction import A1, AST, B1, GAS, SYSTEM, T0, extraction, gas_site, mine_site, seeded_cache, world

from actors.extract import ExtractCargoState
from actors.extraction import ExtractionState, SiteSpec
from actors.extraction.departure import departs_for, expected
from actors.extraction.rates import DEFAULT_RATE, RATE_SAMPLES, add_sample, rate_of, sample_of, site_rate
from actors.extraction.sizing import site_need, transport_sizing
from runtime.store import StateStore


def extracted(units: int, jettisoned: int, seconds: int) -> ExtractCargoState:
    return ExtractCargoState(at=AST, extractions=3, extracted={"IRON_ORE": units}, jettisoned={"ICE_WATER": jettisoned},
                             first_extract_at=T0, cooldown_until=T0 + timedelta(seconds=seconds))


def test_rates_are_measured_from_kept_units_over_extracting_time():
    rates: dict = {}
    assert rate_of(rates, "M1") == DEFAULT_RATE
    add_sample(rates, "M1", sample_of(extracted(12, 2, 200)))
    add_sample(rates, "M1", sample_of(ExtractCargoState(at=AST)))  # did not extract: no sample
    assert rates == {"M1": [[10.0, 200.0]]} and rate_of(rates, "M1") == 0.05
    for _ in range(RATE_SAMPLES + 2):
        add_sample(rates, "M1", [30.0, 300.0])
    assert len(rates["M1"]) == RATE_SAMPLES and rate_of(rates, "M1") == 0.1
    site = SiteSpec(waypoint=AST, extractors=["M1", "M2"])
    assert site_rate(rates, site) == 0.1 + DEFAULT_RATE and site_rate(rates, site, {"M2"}) == DEFAULT_RATE


def test_expected_units_on_arrival():
    outlook = {"held": 10, "rate": 0.1, "capacity": 40, "committed": 0}
    assert expected(outlook, 100) == (20, False)
    assert expected(outlook, 400) == (40, True)  # capped at what the site can hold
    assert expected({**outlook, "committed": 16}, 100) == (4, False)  # a transport already heading there


class Ctx:
    supervisor = None

    def __init__(self, cache=None):
        self.cache = cache


def test_a_transport_leaves_once_the_site_will_fill_it_on_arrival():
    s = extraction([mine_site(extractors=["M1", "M2"])], system=SYSTEM)
    s.capacity, s.speed, s.location = {"T1": 16, "M1": 8, "M2": 8}, {"T1": 10}, {"T1": A1}
    ctx = Ctx(seeded_cache(StateStore.in_memory()))
    s.rates = {"M1": [[4.0, 100.0]], "M2": [[4.0, 100.0]]}  # 0.08/s; A1 -> AST: 50 in BURN at speed 10, 78 s
    assert departs_for(s, ctx, "T1", {}).waypoint == AST  # no transport at the site or on its way: it waits there
    s.transports, s.legs, s.heading = ["T1", "T2"], {"T2": "leg"}, {"T2": AST}
    assert departs_for(s, ctx, "T1", {}) is None  # covered; nothing there, no trip time known
    s.rates = {"M1": [[16.0, 100.0]], "M2": [[16.0, 100.0]]}  # 0.32/s x 78 s = 25 > 16 (capped at the holds)
    assert departs_for(s, ctx, "T1", {A1: (0, 0), AST: (30, 40)}).waypoint == AST
    s.burn = False  # CRUISE: 140 s
    s.rates = {"M1": [[6.0, 100.0]], "M2": [[6.0, 100.0]]}  # 0.12/s x 140 = 16.8
    assert departs_for(s, ctx, "T1", {A1: (0, 0), AST: (30, 40)}).waypoint == AST
    s.cargo = {"T1": {"FUEL": 2}}  # less room: still enough
    s.heading = {"T2": AST}
    assert departs_for(s, ctx, "T1", {A1: (0, 0), AST: (30, 40)}) is not None


def test_a_small_site_fills_a_big_transport_when_full():
    s = extraction([mine_site()], system=SYSTEM)
    s.capacity, s.location = {"T1": 80, "M1": 8}, {"T1": AST}
    s.rates = {"M1": [[10.0, 10.0]]}
    s.transports, s.legs, s.heading = ["T1", "T2"], {"T2": "leg"}, {"T2": AST}
    assert departs_for(s, Ctx(), "T1", {}) is None  # full on arrival, but nothing held now
    outlook = {"held": 8, "rate": 1.0, "capacity": 8, "committed": 0}
    assert expected(outlook, 0) == (8, True)


def test_keep_threshold_from_the_sites_best_good():
    site = mine_site()
    assert site.keep_above({"IRON_ORE": 60.0, "ICE_WATER": 13.0}, 0.35) == 21.0
    assert site.keep_above({}, 0.35) == 0.0
    assert mine_site(min_value=5).keep_above({"IRON_ORE": 60.0}, 0.35) == 5


def test_transports_needed_per_site_and_in_all():
    s = extraction([mine_site(), gas_site()], transports=("T1",), system=SYSTEM)
    s.capacity, s.speed = {"T1": 40}, {"T1": 10}
    s.rates = {"M1": [[36.0, 360.0]], "D1": [[18.0, 360.0]]}  # 360/h and 180/h
    s.sale_point = {AST: B1}
    coords = {AST: (30, 40), B1: (60, 0), A1: (0, 0), GAS: (0, 60)}
    need = site_need(s, coords, [A1, B1], s.sites[0], 10, 40)  # AST -> B1: 50, BURN 78 s each way
    assert need["cycle_seconds"] == 2 * 78 + 120 and need["units_per_hour"] == 360.0
    assert need["needed"] == round(0.1 * 276 / 40, 2) and need["needed_by_hold"]["80"] == round(0.1 * 276 / 80, 2)
    gas = site_need(s, coords, [A1, B1], s.sites[1], 10, 40)
    assert gas["sale_point"] == A1  # no sale yet: the nearest market
    sizing = transport_sizing(s, Ctx(seeded_cache(StateStore.in_memory())))
    assert sizing["hold"] == 40 and sizing["transports"] == 1 and set(sizing["sites"]) == {AST, GAS}
    assert sizing["needed"] == round(sum(n["needed"] for n in sizing["sites"].values()), 2)
    assert sizing["needed_ships"] >= 1


async def test_sizing_and_rates_reach_the_state():
    from harness.crash import run_actor
    final, _ = await run_actor(world(), StateStore.in_memory(), extraction(), cache=seeded_cache)
    assert isinstance(final, ExtractionState) and final.rates["M1"] and final.sizing["sites"][AST]["needed"] > 0
    assert final.location["T1"] == B1 and final.sale_point == {AST: B1}
