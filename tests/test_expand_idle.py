"""Idle haulers trade in new systems before any is bought: several at once where the prices pay several ships, none
that carries cargo, none moved again before its dwell, and only where the gain clearly pays the jumps."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from scripts.common.api import ShipInfo
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.hq import Operation
from scripts.expand.look import Look
from scripts.expand.markets.acquire import acquire
from scripts.expand.markets.look_types import Markets, SystemTrade
from scripts.expand.markets.pools import manage, size_pools
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


class Hq:
    async def markets(self, system):
        return [SimpleNamespace(symbol=f"{system}-M")]

    async def connections(self, system):
        return ["X1-A-GATE"] if system == "X1-H" else ["X1-H-GATE"]

    async def ship_speed(self, symbol):
        return 10

    async def ship_type_prices(self, ship_type):
        return [SimpleNamespace(purchase_price=100_000)]

    async def budget_room(self, key, kind):
        return 10_000_000


def ship(symbol: str, system: str, cargo: int = 0) -> ShipInfo:
    return ShipInfo(symbol=symbol, role="TRANSPORT", frame="FRAME_SHUTTLE", system=system, waypoint=f"{system}-M",
                    nav_status="DOCKED", fuel_capacity=300, cargo_capacity=40, cargo_units=cargo)


async def _acquire(away: SystemTrade, spare=(), record=None, moved=None):
    ships = [ship("T-1", "X1-H", cargo=10), ship("T-2", "X1-H"), ship("T-3", "X1-H"), ship("T-4", "X1-H")]
    look = Look(NOW, "X1-H", 500_000, ships=ships)
    progress = ExpandProgress(agent="A", reset_at=NOW + timedelta(hours=100), systems={"X1-A": {"depth": 1}},
                              markets={"X1-H": SystemMarket(), "X1-A": record or SystemMarket()}, moved=moved or {})
    home = SystemTrade("X1-H", spare=list(spare))
    markets = Markets(look, {"X1-H": home, "X1-A": away})
    return await acquire(Hq(), markets, progress, CFG), progress


def away(values=(), pool=False, **kwargs) -> SystemTrade:
    member = {"ship": "T-9", "role": "ship"}
    op = Operation(id="p", kind="trade", status="running", ships=[member]) if pool else None
    return SystemTrade("X1-A", quote=100_000, pool=op, values=values, **kwargs)


def sent(actions) -> list[str]:
    return [a.command.ships["ship"][0] for a in actions if a.command and a.command.kind == "station"]


async def test_idle_haulers_with_empty_holds_jump_in_several_at_once_before_any_is_bought():
    actions, progress = await _acquire(away((90_000, 60_000, 30_000)), spare=["T-1", "T-2", "T-3", "T-4"],
                                       record=SystemMarket(size=3))
    assert sent(actions) == ["T-2", "T-3", "T-4"] == list(progress.sent) == list(progress.moved)
    assert len(actions) == 3


async def test_ships_on_their_way_are_not_sent_again():
    trade = away((90_000, 60_000), coming=1)
    actions, _ = await _acquire(trade, spare=["T-2", "T-3"], record=SystemMarket(size=2))
    assert sent(actions) == ["T-2"]


async def test_a_ship_is_not_jumped_again_before_its_dwell():
    moved = {"T-2": NOW - timedelta(seconds=CFG.min_dwell - 1), "T-3": NOW - timedelta(seconds=CFG.min_dwell)}
    actions, _ = await _acquire(away((90_000, 60_000)), spare=["T-2", "T-3"], record=SystemMarket(size=2), moved=moved)
    assert sent(actions) == ["T-3"]


async def test_no_ship_jumps_for_less_than_clearly_pays_the_jump():
    actions, _ = await _acquire(away((8_000,)), spare=["T-2"], record=SystemMarket(size=1))
    assert sent(actions) == []


async def test_a_ship_leaves_a_system_that_wants_it_only_for_clearly_more():
    for values, moved in (((14_000,), []), ((42_000,), ["T-2"])):
        home = SystemTrade("X1-H", spare=["T-2"], values=(9_000,))
        look = Look(NOW, "X1-H", 500_000, ships=[ship("T-2", "X1-H")])
        progress = ExpandProgress(agent="A", systems={"X1-A": {"depth": 1}},
                                  markets={"X1-H": SystemMarket(size=1), "X1-A": SystemMarket(size=1)})
        actions = await acquire(Hq(), Markets(look, {"X1-H": home, "X1-A": away(values)}), progress, CFG)
        assert sent(actions) == moved and home.spare == [s for s in ["T-2"] if s not in moved]


async def test_no_further_ship_is_bought_on_the_price_estimate_alone():
    actions, _ = await _acquire(away((90_000, 60_000), pool=True), record=SystemMarket(size=2))
    assert actions == []


def test_spare_ships_in_the_system_join_the_pool_together():
    trade = away((90_000, 60_000, 30_000), pool=True, spare=["T-2", "T-3"])
    progress = ExpandProgress(agent="A", markets={"X1-A": SystemMarket()})
    markets = Markets(Look(NOW, "X1-H", 0), {"X1-A": trade})
    size_pools(markets, progress, CFG)
    actions = manage(markets, progress, CFG)
    assert actions[0].command.ships == ["T-2", "T-3"] and progress.markets["X1-A"].size == 3


async def test_each_gate_is_read_once_a_tick_however_many_ships_and_systems_ask():
    class Counting(Hq):
        asked: list[str] = []

        async def connections(self, system):
            self.asked.append(system)
            return await super().connections(system)

    ships = [ship("T-2", "X1-H"), ship("T-3", "X1-H")]
    progress = ExpandProgress(agent="A", systems={"X1-A": {"depth": 1}},
                              markets={"X1-H": SystemMarket(), "X1-A": SystemMarket(size=2)})
    markets = Markets(Look(NOW, "X1-H", 500_000, ships=ships),
                      {"X1-H": SystemTrade("X1-H", spare=["T-2", "T-3"]), "X1-A": away((90_000, 60_000))})
    assert sent(await acquire(Counting(), markets, progress, CFG)) == ["T-2", "T-3"]
    assert Counting.asked == ["X1-H"]
