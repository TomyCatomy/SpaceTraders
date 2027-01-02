"""What the live run showed: a thin route got a ship, a sent ship was sent again, and buying goods read as a loss."""
from datetime import datetime, timedelta

from scripts.common.api import ShipInfo
from scripts.expand import ExpandConfig
from scripts.expand.look import Look
from scripts.expand.markets.look import look_markets
from scripts.expand.money import measure
from scripts.expand.progress import ExpandProgress

NOW = datetime.fromisoformat("2026-12-24T09:13:00+00:00")


class Hq:
    def __init__(self, quotes: dict[str, float]):
        self.quotes, self.rescans = quotes, 0

    async def operations_of(self, kind: str, finished: bool = False) -> list:
        return []

    async def ship_speed(self, symbol: str) -> int:
        return 10

    async def intra_routes(self, *spec):
        return []

    async def trade_rate(self, system: str, *spec) -> float:
        return self.quotes.get(system, 0.0)

    async def rescan(self) -> None:
        self.rescans += 1


def ship(system: str) -> ShipInfo:
    return ShipInfo(symbol="T-9", role="TRANSPORT", frame="FRAME_SHUTTLE", system=system, waypoint=f"{system}-M",
                    nav_status="DOCKED", fuel_capacity=300, cargo_capacity=40)


def progress(**kwargs) -> ExpandProgress:
    return ExpandProgress(agent="T", **kwargs)


async def test_a_route_too_thin_to_feed_a_ship_counts_as_none():
    look = Look(NOW, "X1-H", 1_000_000)
    found = await look_markets(Hq({"X1-H": 248_000.0, "X1-B": 4_800.0}), look, progress(systems={"X1-B": {"depth": 1}}),
                               ExpandConfig())
    assert found.systems["X1-H"].quote == 248_000 and found.systems["X1-B"].quote == 0


async def test_a_ship_just_sent_is_not_spare_where_the_scan_still_shows_it():
    hq, record = Hq({}), progress(sent={"T-9": ("X1-B", NOW - timedelta(minutes=5))})
    look = Look(NOW, "X1-H", 1_000_000, ships=[ship("X1-H")])
    found = await look_markets(hq, look, record, ExpandConfig())
    assert found.systems["X1-H"].spare == [] and hq.rescans == 1

    look.ships = [ship("X1-H")]
    look.now = NOW + timedelta(hours=1)  # it never arrived: it is ours to use again
    assert (await look_markets(hq, look, record, ExpandConfig())).systems["X1-H"].spare == ["T-9"]


def test_goods_bought_for_a_contract_not_yet_paid_do_not_hide_what_is_earned():
    look = Look(NOW, "X1-H", 1_000_000, window={"SELL": (100_000, 1), "PURCHASE": (-180_000, 1)},
                long={"SELL": (2_300_000, 1), "CONTRACT": (500_000, 0), "PURCHASE": (-2_400_000, 1)})
    assert measure(look, ExpandConfig())["rate"] > 0
