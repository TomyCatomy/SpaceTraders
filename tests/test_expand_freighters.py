"""Buying the freighters: saved for in the piggy bank, one at a time up to the number wanted, for the system that pays
one most, only if it repays before the reset; and hauling's ships are not the pools'."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from scripts.common.api import ShipInfo
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.budget import fund_body
from scripts.expand.freighters import freighters
from scripts.expand.look import Look
from scripts.expand.markets.look import haulers
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


def _route(system: str, profit: int):
    plan = SimpleNamespace(good=system, buy_market=f"{system}-BUY", sell_market=f"{system}-SELL", units=490,
                           buy_volume=490, sell_volume=490, cost=100_000, revenue=100_000 + profit, fuel_cost=0)
    return SimpleNamespace(plan=plan, cycle_seconds=600.0, credits_per_hour=profit * 6)


class Hq:
    def __init__(self, room: int, price: int = 4_000_000, profits=None):
        self.room, self.price = room, price
        self.profits = profits or {"X1-H": 50_000, "X1-A": 200_000}

    async def ship_type_prices(self, ship_type):
        return [SimpleNamespace(purchase_price=self.price)]

    async def intra_routes(self, system, speed, cargo, fuel, max_age):
        assert cargo == 490
        return [_route(system, self.profits[system])] if system in self.profits else []

    async def connections(self, system):
        return [f"X1-{'A' if system == 'X1-H' else 'H'}-GATE"]

    async def budget_room(self, key, kind):
        assert key.startswith("ship:SHIP_BULK_FREIGHTER:")
        return self.room


def _ship(name: str, cargo: int, system: str = "X1-H", role: str = "HAULER") -> ShipInfo:
    return ShipInfo(symbol=name, role=role, frame="FRAME", system=system, waypoint=f"{system}-M",
                    nav_status="DOCKED", fuel_capacity=400, cargo_capacity=cargo)


def _progress(**kwargs) -> ExpandProgress:
    markets = {"X1-A": SystemMarket(quote=500_000), "X1-H": SystemMarket(quote=100_000)}
    return ExpandProgress(agent="A", markets=markets, systems={"X1-A": {"depth": 1}}, **kwargs)


def _look(*ships: ShipInfo, running=()) -> Look:
    return Look(NOW, "X1-H", 9_000_000, ships=list(ships), running_kinds=set(running), jump_price=5_000)


async def test_it_saves_for_a_freighter_and_orders_it_for_the_best_system_once_it_can():
    progress = _progress()
    waiting = await freighters(Hq(1_000_000), _look(), progress, CFG)
    assert waiting[0].command is None and progress.freighter_fund == 4_205_250  # price, one jump, 5%

    order = (await freighters(Hq(5_000_000), _look(), progress, CFG))[0].command
    assert (order.ship_type, order.count, order.delivery, order.deliver_to) == (
        "SHIP_BULK_FREIGHTER", 1, True, "X1-A-BUY")


async def test_a_freighter_already_there_sends_the_next_one_elsewhere():
    progress = _progress()
    order = (await freighters(Hq(5_000_000), _look(_ship("F1", 490, "X1-A")), progress, CFG))[0]
    assert order.command.deliver_to == "X1-H-BUY" and "freighter 2 of 5" in order.text


async def test_none_beyond_the_number_wanted_and_none_that_would_not_repay():
    fleet = [_ship(f"F{i}", 490) for i in range(5)]
    progress = _progress(freighter_fund=4_205_250)
    assert await freighters(Hq(9_000_000), _look(*fleet), progress, CFG) == [] and progress.freighter_fund == 0

    progress = _progress(reset_at=NOW + timedelta(hours=1))
    waiting = await freighters(Hq(9_000_000), _look(), progress, CFG)
    assert "pay back" in waiting[0].text and progress.freighter_fund == 0


async def test_while_an_order_runs_or_was_just_sent_no_other_is_and_the_saving_stays():
    progress = _progress(freighter_fund=4_205_250)
    assert await freighters(Hq(9_000_000), _look(running=["buy_ships"]), progress, CFG) == []
    progress.attempts["freighter"] = NOW - timedelta(seconds=60)
    assert await freighters(Hq(9_000_000), _look(), progress, CFG) == []
    assert progress.freighter_fund == 4_205_250


def test_the_pools_get_no_ship_hauling_takes():
    look = _look(_ship("SHUTTLE", 40), _ship("FREIGHTER", 490), _ship("COMMAND", 40, role="COMMAND"))
    assert [s.symbol for s in haulers(look, CFG)] == ["SHUTTLE"]
    assert [s.symbol for s in haulers(look, ExpandConfig(haul=False))] == ["SHUTTLE", "FREIGHTER"]


def test_jumps_do_not_draw_on_the_freighter_savings_unless_jumps_are_saved_for_too():
    assert [r["kind"] for r in fund_body(0, CFG, 4_000_000)["routes"]] == ["SHIP"]
    both = fund_body(10_000, CFG, 4_000_000)
    assert [r["kind"] for r in both["routes"]] == ["SHIP", "SHIP", "JUMP"] and both["target"] == 4_010_000
