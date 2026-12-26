"""A system's ships from its current prices: independent routes, each only for the rounds its own price impact leaves,
corrected by what rounds made of their plans; a pool grows at once and shrinks only after being too big for a while."""
from datetime import UTC, datetime, timedelta

from scripts.expand import ExpandConfig
from scripts.expand.hq import IntraRoute, Leg, Operation
from scripts.expand.look import Look
from scripts.expand.markets.depth import paying, route_work, ship_values
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.resize import resize
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


def route(good: str, revenue: int, cost: int = 100_000, seconds: float = 900, sell: str = "S") -> IntraRoute:
    leg = Leg(good=good, buy_market="B", sell_market=sell, units=40, buy_volume=60, sell_volume=60, cost=cost,
              revenue=revenue, fuel_cost=0)
    return IntraRoute(credits_per_hour=(revenue - cost) / seconds * 3600, cycle_seconds=seconds, plan=leg)


def test_a_route_pays_only_the_rounds_its_price_impact_leaves():
    rounds = route_work(route("IRON", 120_000, seconds=20), 1.0, CFG)
    assert len(rounds) == 3 and rounds[0].profit == 20_000 > rounds[1].profit > rounds[2].profit


def test_each_independent_route_feeds_a_further_ship():
    routes = [route(good, 160_000, seconds=3600) for good in ("IRON", "GOLD", "ICE")]
    values = ship_values([*routes, route("IRON", 150_000, seconds=3600, sell="T")], 1.0, CFG)
    assert paying(values, 6_000) == 3 and values[0] > 40_000


def test_measured_results_below_plan_lower_the_estimate():
    routes = [route("IRON", 130_000)]
    assert sum(ship_values(routes, 0.5, CFG)) < sum(ship_values(routes, 1.0, CFG)) / 1.9


def _resize(record: SystemMarket, values: tuple, members: int, at: float = 0, **kwargs) -> int:
    ships = [{"ship": f"T-{i}", "role": "ship"} for i in range(members)]
    pool = Operation(id="p", kind="trade", status="running", ships=ships)
    trade = SystemTrade("X1-A", quote=100_000, pool=pool, values=values, **kwargs)
    resize(trade, record, Markets(Look(NOW + timedelta(seconds=at), "X1-H", 0), {}), CFG)
    return record.size


def test_one_low_reading_recalls_nothing_and_a_lasting_one_drops_a_ship_at_a_time():
    record = SystemMarket()
    assert _resize(record, (50_000, 40_000, 30_000), members=1) == 3
    assert _resize(record, (50_000,), members=3, at=60) == 3
    assert _resize(record, (50_000, 40_000, 30_000), members=3, at=120) == 3 and record.surplus_since is None
    assert _resize(record, (50_000,), members=3, at=180) == 3
    assert _resize(record, (50_000,), members=3, at=180 + CFG.shrink_seconds) == 2
    assert _resize(record, (50_000,), members=2, at=240 + CFG.shrink_seconds) == 2


def test_wanted_ships_that_never_arrived_are_dropped_at_once():
    record = SystemMarket(size=4)
    assert _resize(record, (50_000,), members=1) == 1


def test_the_factor_follows_the_measured_ratio_once_an_interval():
    record = SystemMarket()
    _resize(record, (50_000,), members=1, ratio=0.5)
    _resize(record, (50_000,), members=1, at=60, ratio=0.5)
    assert record.factor == 0.85
