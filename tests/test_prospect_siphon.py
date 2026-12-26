"""The siphon / mining estimates follow the extraction operation's cycle model and prefer measured rates."""
from datetime import timedelta

from support.extraction import GAS, SIPHON, T0, seed
from support.prospects import store_yard
from support.sell_here import GM, sell_here_world

from actors.extraction import ExtractionState, Hauler, SiteSpec
from actors.extraction.earnings import extractor_cooldown, extractor_yield
from actors.fetch import FetchShipState
from actors.prospect.opportunities import extraction_prospects, measured_credits, measured_rates
from actors.prospect.opportunities.sale_model import Spot, spot_cycle
from actors.sell.route import sale_revenue
from models.fleet.ship import Ship
from runtime.cache import SqlFetchCache
from runtime.store import StateStore

HOLD = 15


def drone_world(volume: int = 10):
    """The sell-here world with a 15-hold siphon drone (siphon I: strength 3, so 4 units per extraction) at GAS."""
    server = sell_here_world()
    server.waypoints[GM].goods["HYDROCARBON"].volume = volume
    server.waypoints[GM].goods["LIQUID_HYDROGEN"].volume = volume
    server.add_ship("D15", GAS, status="IN_ORBIT", mounts=[SIPHON], cargo_capacity=HOLD, fuel=100, fuel_capacity=100,
                    speed=10, role="EXCAVATOR", frame="FRAME_DRONE")
    return server


def reader_of(server):
    cache = seed(SqlFetchCache(StateStore.in_memory().engine), server)
    store_yard(cache, "X1-TEST-B1", {"SHIP_SIPHON_DRONE": 30_000})
    body = server._ship_json(server.ships["D15"])
    body["mounts"][0]["strength"] = 3
    ship = Ship.model_validate(body)
    cache.store(FetchShipState(ship="D15", result=ship, fetched_at=T0))
    return cache, ship


def gas(cache, **kwargs):
    found = extraction_prospects(cache.reader, T0, Hauler(10, 40), mode="SIPHON", **kwargs)
    return next(p for p in found if p.waypoint == GAS)


def operation_cycle(ship, volume: int) -> float:
    """What the operation does by hand: fill the hold with whole extractions, sell each kept gas in lots."""
    units = int(HOLD // extractor_yield(ship, "SIPHON")) * 4
    fill = units / extractor_yield(ship, "SIPHON") * extractor_cooldown(ship)
    revenue = sum(sale_revenue(units // 3, price, volume, 0.05) for price in (45, 35))  # nitrogen: no market
    return revenue * 3600 / fill


def test_the_spot_estimate_is_the_operations_own_cycle_not_units_times_price():
    cache, ship = reader_of(drone_world())
    p = gas(cache)
    assert extractor_yield(ship, "SIPHON") == 4 and p.source == "model" and p.rate_source == "fleet"
    assert 0.9 * operation_cycle(ship, 10) <= p.here_credits_per_hour <= 1.1 * operation_cycle(ship, 10)


def test_a_thin_market_costs_the_drone_its_own_price_impact():
    deep, _ = reader_of(drone_world(volume=20))
    thin, _ = reader_of(drone_world(volume=1))
    assert gas(thin).here_credits_per_hour < 0.95 * gas(deep).here_credits_per_hour
    assert gas(thin).credits_per_hour < gas(deep).credits_per_hour  # transports' lots move prices too


def test_the_cycle_is_held_back_by_a_far_sale_and_by_jettisoned_goods():
    near = spot_cycle({"A": 0.5, "B": 0.5}, {"A": Spot(50, 10), "B": Spot(50, 10)}, 4, 70, 15)
    far = spot_cycle({"A": 0.5, "B": 0.5}, {"A": Spot(50, 10, 400), "B": Spot(50, 10, 400)}, 4, 70, 15)
    half = spot_cycle({"A": 0.5, "B": 0.5}, {"A": Spot(50, 10)}, 4, 70, 15)
    assert (near.units, near.seconds) == (12, 210.0) and far.seconds > near.seconds
    assert half.credits_per_hour < near.credits_per_hour * 0.6


def test_a_measured_rate_scales_the_cycle_and_is_labelled_measured():
    cache, _ = reader_of(drone_world())
    state = ExtractionState(sites=[SiteSpec(waypoint=GAS, mode="SIPHON", extractors=["D15"])],
                            rates={"D15": [[10.0, 200.0]]})  # 0.05 units/s: slower than the model's 4 per 70 s
    p = gas(cache, measured=measured_rates([state]))
    modelled = gas(cache)
    assert p.source == "measured" and p.rate_source == "measured" and p.units_per_hour == 180.0
    assert p.here_credits_per_hour < modelled.here_credits_per_hour


def test_measured_credits_replace_the_estimate_once_the_ledger_spans_long_enough():
    cache, _ = reader_of(drone_world())
    state = ExtractionState(sites=[SiteSpec(waypoint=GAS, mode="SIPHON", extractors=["D15"])])
    entry = {"kind": "SELL", "amount": 4_000, "ship": "D15", "good": "HYDROCARBON", "units": 9, "waypoint": GM,
             "actor_id": "a", "actor_kind": "extraction"}
    cache.note_ledger([{**entry, "key": "k1", "at": T0}], T0)
    now = T0 + timedelta(hours=2)
    assert measured_credits([state], cache.reader, T0 + timedelta(minutes=10)) == {}  # one cycle proves nothing
    measured = measured_credits([state], cache.reader, now)
    assert measured == {GAS: 2_000.0}
    p = gas(cache, measured_credits=measured)
    assert (p.source, p.measured_credits_per_hour, p.best_credits_per_hour) == ("measured", 2_000.0, 2_000.0)


def test_a_site_that_loses_money_has_no_payback_time():
    cache, _ = reader_of(drone_world())
    p = gas(cache, measured_credits={GAS: -500.0})
    assert p.best_credits_per_hour == -500.0 and p.drone.price is not None and p.payback_hours is None
