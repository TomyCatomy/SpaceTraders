"""The budgets of the exploring run: a piggy bank for the trader that pays back before the reset (the startup run's
ship fund taken over), and behind it an expansion budget that takes everything left."""
from datetime import UTC, datetime, timedelta
from math import log
from types import SimpleNamespace

import pytest
from support.expand import hooks, options
from support.expand_markets import rich_neighbour, serving
from support.hq import on_loop
from support.startup_kill import killed_when

from runtime.budget import Budget, BudgetSpec, ClaimKind
from runtime.budget.stored import load_specs
from runtime.clock import FakeClock
from runtime.store import StateStore
from scripts.common.api import ShipInfo
from scripts.expand import ExpandConfig, ExpandProgress, run_expand
from scripts.expand.budget import expansion_body, fund_body, keep_budgets
from scripts.expand.hq import Operation
from scripts.expand.look import Look
from scripts.expand.markets.acquire import acquire
from scripts.expand.markets.depth import purchase_hours, repays, trading_systems
from scripts.expand.markets.look import Markets, SystemTrade
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


class Hq:
    def __init__(self, room: int):
        self.room, self.written = room, []

    async def markets(self, system):
        return [SimpleNamespace(symbol=f"{system}-M")]

    async def connections(self, system):
        return ["X1-0-GATE"] if system == "X1-H" else ["X1-H-GATE"]

    async def ship_type_prices(self, ship_type):
        return [SimpleNamespace(purchase_price=100_000)]

    async def budget_room(self, key, kind):
        return self.room

    async def request_share(self, minutes):
        return 0.0

    async def ledger_groups(self, *group_by, since=None):
        return []

    async def set_budget(self, name, body):
        self.written.append((name, body["target"]))

    async def remove_budget(self, name):
        self.written.append((name, 0))


def _trading(system: str) -> SystemTrade:
    member = {"ship": f"T-{system}", "role": "ship"}
    return SystemTrade(system, pool=Operation(id=system, kind="trade", status="running", ships=[member]))


async def _acquire(room: int, hours: float = 100, busy: str | None = None, saved: int = 0, incoming: int = 0,
                   trading: int = 3, idle: str | None = None, values=()):
    """A trader is wanted at home; `trading` other systems have one (x), `idle`: a hauler in X1-0 nobody needs."""
    look = Look(NOW, "X1-H", 500_000, gate_complete=True, incoming=incoming)
    progress = ExpandProgress(agent="A", reset_at=NOW + timedelta(hours=hours), ship_fund=saved,
                              markets={"X1-H": SystemMarket()})
    systems = {f"X1-{n}": _trading(f"X1-{n}") for n in range(trading)}
    if idle:
        systems["X1-0"].spare = [idle]
        look.ships = [ShipInfo(symbol=idle, role="TRANSPORT", frame="FRAME_SHUTTLE", system="X1-0", waypoint="X1-0-M",
                               nav_status="DOCKED", fuel_capacity=300, cargo_capacity=40)]
        progress.systems = {"X1-0": {"depth": 1}}
        progress.markets["X1-0"] = SystemMarket(size=0)
    for symbol in systems:
        progress.markets.setdefault(symbol, SystemMarket(size=1))
    markets = Markets(look, {"X1-H": SystemTrade("X1-H", quote=100_000, values=values), **systems}, busy)
    return await acquire(Hq(room), markets, progress, CFG), progress


async def test_it_saves_for_a_trader_it_cannot_pay_yet_and_buys_it_once_it_can():
    actions, progress = await _acquire(room=50_000)
    assert actions[0].command is None and progress.ship_fund == 105_000
    actions, progress = await _acquire(room=105_000)
    assert actions[0].command is not None and progress.ship_fund == 105_000


async def test_nothing_is_saved_for_a_ship_that_would_not_pay_back_before_the_reset():
    actions, progress = await _acquire(room=500_000, hours=1, saved=105_000)
    assert actions[0].command is None and progress.ship_fund == 0


async def test_the_saving_stays_while_the_order_runs_and_ends_once_the_ship_is_paid():
    assert (await _acquire(0, busy="order", saved=105_000))[1].ship_fund == 105_000
    assert (await _acquire(0, busy="order", saved=105_000, incoming=1))[1].ship_fund == 0


@pytest.mark.parametrize("trading", [0, 1, 3])
async def test_a_trader_is_bought_only_if_it_repays_within_ln_of_trading_systems_plus_2_squared(trading):
    hours = log(trading + 2) ** 2
    assert purchase_hours(trading) == hours
    markets = Markets(Look(NOW, "X1-H", 0), {f"X1-{n}": _trading(f"X1-{n}") for n in range(trading)})
    progress = ExpandProgress(agent="A")
    assert trading_systems(markets) == trading
    assert repays(100_000 / hours + 1, 100_000, 0, progress, markets, CFG)
    assert not repays(100_000 / hours - 1, 100_000, 0, progress, markets, CFG)
    assert not repays(100_000 / hours + 1, 100_000, 1, progress, markets, CFG)  # the jump takes of the time
    progress.reset_at = NOW + timedelta(hours=hours / 2)  # and the reset comes first
    assert not repays(100_000 / hours + 1, 100_000, 0, progress, markets, CFG)


async def test_with_too_few_systems_trading_no_trader_is_saved_for():
    actions, progress = await _acquire(room=500_000, trading=2)  # 1.9 h at 50,000/h is short of 100,000
    assert actions[0].command is None and progress.ship_fund == 0


async def test_no_trader_is_bought_while_jumping_an_idle_one_there_is_cheaper():
    actions, progress = await _acquire(room=500_000, idle="I-1", values=(90_000,))
    assert [a.command.kind for a in actions] == ["station"] and progress.ship_fund == 5_250
    actions, progress = await _acquire(room=500_000, idle="I-1")  # not worth the jump yet: still none bought
    assert actions == [] and progress.ship_fund == 0


async def test_the_expansion_budget_takes_everything_and_the_piggy_bank_only_what_is_wanted():
    look = Look(NOW, "X1-H", 900_000, gate_complete=True, owned=7)
    progress, hq = ExpandProgress(agent="A", ship_fund=105_000), Hq(0)
    await keep_budgets(hq, look, progress, CFG)
    progress.ship_fund = 0
    await keep_budgets(hq, look, progress, CFG)
    look.gate_complete = False
    await keep_budgets(hq, look, progress, CFG)
    assert hq.written == [("fuel", 7_000), ("ships", 105_000), ("expansion", 900_000),
                          ("fuel", 7_000), ("ships", 0), ("expansion", 900_000)]


def _room(budget: Budget, key: str, kind: ClaimKind) -> int:
    return budget.room(key, kind, 500_000)


def test_the_piggy_bank_is_filled_before_exploring_and_only_traders_draw_from_it():
    budget = Budget(StateStore.in_memory().engine, FakeClock())
    budget.define(BudgetSpec(name="trading", **{"target": 200_000, "priority": 2, "funding": 3,
                                                "routes": [{"kind": "TRADE"}, {"kind": "CONTRACT"}]}))
    budget.define(BudgetSpec(name="ships", **fund_body(105_000, CFG)))
    budget.define(BudgetSpec(name="expansion", **expansion_body(500_000)))

    assert _room(budget, "ship:SHIP_PROBE:x", ClaimKind.SHIP) == 195_000  # exploring: what the others leave
    assert _room(budget, "jump:x", ClaimKind.JUMP) == 500_000  # a jump draws from them all
    assert _room(budget, "ship:SHIP_LIGHT_SHUTTLE:x", ClaimKind.SHIP) == 300_000
    assert _room(budget, "jump:hauler:x", ClaimKind.JUMP) == 500_000
    assert _room(budget, "contract:c:x", ClaimKind.CONTRACT) == 395_000  # beyond its budget: ahead of exploring


async def test_it_takes_over_hqs_fund_saves_in_it_and_buys_the_trader(tmp_path):
    server, store = rich_neighbour(), StateStore.in_memory()
    server.credits = 100_000
    run = options(tmp_path, settle_seconds=10_000_000.0, buy_traders=True)

    def saving() -> bool:
        fund = load_specs(store.engine).get("ships")
        return fund is not None and 120_750 <= fund.target < 1_900_000  # holds (110,000 + one jump) + 5% for the trader

    with on_loop():
        hook = hooks(server, store)
        hook.hq_serving = serving(store)  # a startup run's ship fund is there already
        await killed_when(saving, run_expand, run, hook, server)
        assert not server.ships_of_frame("FRAME_SHUTTLE")
        assert load_specs(store.engine)["ships"].target < 1_900_000  # the startup run's fund is ours now
        assert "expansion" in load_specs(store.engine)
        server.credits += 500_000
        await killed_when(lambda: server.ships_of_frame("FRAME_SHUTTLE"), run_expand, run, hooks(server, store),
                          server)
