"""Idle haulers trade in new systems before any is bought: several where independent routes pay, and none that
carries cargo."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from scripts.common.api import ShipInfo
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.hq import IntraRoute, Leg, Operation
from scripts.expand.look import Look
from scripts.expand.markets.acquire import acquire
from scripts.expand.markets.depth import independent
from scripts.expand.markets.look import Markets, SystemTrade
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


def route(good: str, rate: float, sell: str = "S") -> IntraRoute:
    return IntraRoute(credits_per_hour=rate, plan=Leg(good=good, buy_market="B", sell_market=sell))


class Hq:
    def __init__(self, routes=()):
        self.routes = list(routes)

    async def markets(self, system):
        return [SimpleNamespace(symbol=f"{system}-M")]

    async def connections(self, system):
        return ["X1-A-GATE"] if system == "X1-H" else ["X1-H-GATE"]

    async def ship_speed(self, symbol):
        return 10

    async def intra_routes(self, *spec):
        return self.routes

    async def ship_type_prices(self, ship_type):
        return [SimpleNamespace(purchase_price=100_000)]

    async def budget_room(self, key, kind):
        return 10_000_000


def ship(symbol: str, system: str, cargo: int = 0) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="TRANSPORT", frame="FRAME_SHUTTLE", system=system, waypoint=f"{system}-M",
                    nav_status="DOCKED", fuel_capacity=300, cargo_capacity=40, cargo_units=cargo)


async def _acquire(away: SystemTrade, spare=(), record=None, routes=()):
    ships = [ship("T-1", "X1-H", cargo=10), ship("T-2", "X1-H")]
    look = Look(NOW, "X1-H", 500_000, ships=ships)
    progress = ExpandProgress(agent="A", reset_at=NOW + timedelta(hours=100), systems={"X1-A": {"depth": 1}},
                              markets={"X1-H": SystemMarket(), "X1-A": record or SystemMarket()})
    home = SystemTrade("X1-H", spare=list(spare))
    return await acquire(Hq(routes), Markets(look, {"X1-H": home, "X1-A": away}), progress, CFG), progress


def pool() -> SystemTrade:
    member = {"ship": "T-9", "role": "ship"}
    return SystemTrade("X1-A", quote=100_000, pool=Operation(id="p", kind="trade", status="running", ships=[member]))


def test_a_route_sharing_a_purchase_or_a_sale_with_a_better_one_feeds_no_further_ship():
    routes = [route("IRON", 100_000), route("IRON", 90_000, sell="T"), route("GOLD", 60_000), route("ICE", 100)]
    assert independent(routes, CFG) == [50_000, 30_000]


async def test_an_idle_hauler_with_an_empty_hold_jumps_in_before_one_is_bought():
    actions, progress = await _acquire(SystemTrade("X1-A", quote=100_000), spare=["T-1", "T-2"])
    assert actions[0].command.kind == "station" and actions[0].command.ships == {"ship": ["T-2"]}
    assert list(progress.sent) == ["T-2"]


async def test_a_second_independent_route_takes_a_second_idle_hauler_and_the_pool_keeps_it():
    record, routes = SystemMarket(size=1), [route("IRON", 100_000), route("GOLD", 60_000, sell="T")]
    actions, _ = await _acquire(pool(), spare=["T-2"], record=record, routes=routes)
    assert actions[0].command.kind == "station" and record.size == 2


async def test_no_further_ship_is_bought_on_the_estimate_nor_sent_once_measured():
    routes = [route("IRON", 100_000), route("GOLD", 60_000, sell="T")]
    assert (await _acquire(pool(), record=SystemMarket(size=1), routes=routes))[0] == []
    measured = SystemMarket(size=1, measured=True)
    assert (await _acquire(pool(), spare=["T-2"], record=measured, routes=routes))[0] == []
