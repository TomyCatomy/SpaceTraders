"""The expansion budget: it holds what the next steps cost (a needed first probe, further systems, a trader that
pays back before the reset), pays ships and jumps, and takes over the ship fund it finds in HQ."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from support.expand import hooks, options
from support.expand_markets import rich_neighbour, serving
from support.hq import on_loop
from support.startup_kill import killed_when

from runtime.budget.stored import load_specs
from runtime.store import StateStore
from scripts.expand import ExpandConfig, ExpandPhase, ExpandProgress, run_expand
from scripts.expand.budget import keep_expansion_budget, target
from scripts.expand.hq import ExploreView, Operation
from scripts.expand.look import Look
from scripts.expand.markets.acquire import acquire
from scripts.expand.markets.look import Markets, SystemTrade
from scripts.expand.money import measure
from scripts.expand.progress import SystemMarket

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig()


class Hq:
    def __init__(self, room: int):
        self.room, self.written = room, []

    async def markets(self, system):
        return [SimpleNamespace(symbol=f"{system}-M")]

    async def ship_type_prices(self, ship_type):
        return [SimpleNamespace(purchase_price=100_000)]

    async def budget_room(self, key, kind):
        return self.room

    async def set_budget(self, name, body):
        self.written.append((name, body["target"]))

    async def remove_budget(self, name):
        self.written.append((name, 0))


async def _acquire(room: int, hours: float = 100, busy: str | None = None, saved: int = 0, incoming: int = 0):
    look = Look(NOW, "X1-H", 500_000, gate_complete=True, incoming=incoming)
    progress = ExpandProgress(agent="A", reset_at=NOW + timedelta(hours=hours), ship_fund=saved,
                              markets={"X1-H": SystemMarket()})
    markets = Markets(look, {"X1-H": SystemTrade("X1-H", quote=100_000)}, busy)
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


async def test_a_first_probe_is_held_for_and_nothing_is_touched_before_the_gate():
    look = Look(NOW, "X1-H", 10_000, gate_complete=True, probe_price=20_000)
    progress, hq = ExpandProgress(agent="A"), Hq(0)
    assert target(look, progress, CFG) == 47_250  # the probe, and one system: a probe and a jump, plus 5%
    await keep_expansion_budget(hq, look, progress, CFG)
    look.gate_complete = False
    await keep_expansion_budget(hq, look, progress, CFG)
    assert hq.written == [("expansion", 47_250), ("ships", 0)]


def test_it_holds_the_next_systems_in_reach_up_to_max_systems_and_the_saved_trader():
    view = ExploreView(actor_id="e1", systems=[], probes=[], frontier=["A", "B", "C"])
    op = Operation(id="e1", kind="explore", status="running")
    look = Look(NOW, "X1-H", 1_000_000, probe_price=20_000, running=op, view=view)
    progress = ExpandProgress(agent="A", phase=ExpandPhase.EXPLORE, ship_fund=105_000)
    assert target(look, progress, CFG) == 3 * 26_250 + 105_000
    assert target(look, progress, ExpandConfig(max_systems=1)) == 26_250 + 105_000
    look.reset_at = NOW + timedelta(hours=1)  # no further system would pay back
    assert target(look, progress, CFG) == 105_000


def test_the_exploration_does_not_spend_what_is_saved():
    look = Look(NOW, "X1-H", 200_000, window={"SELL": (1_000, 1)})
    free = measure(look, CFG).affordable
    look.saving = 105_000
    assert measure(look, CFG).affordable < free


async def test_it_takes_over_hqs_fund_saves_in_it_and_buys_the_trader(tmp_path):
    server, store = rich_neighbour(), StateStore.in_memory()
    server.credits = 100_000
    run = options(tmp_path, settle_seconds=10_000_000.0)

    def saving() -> bool:
        fund = load_specs(store.engine).get("expansion")
        return fund is not None and fund.target >= 120_750  # holds (110,000 + one jump) + 5% for the trader

    with on_loop():
        hook = hooks(server, store)
        hook.hq_serving = serving(store)  # a startup run's ship fund is there already
        await killed_when(saving, run_expand, run, hook, server)
        assert not server.ships_of_frame("FRAME_SHUTTLE")
        assert "ships" not in load_specs(store.engine)
        server.credits += 500_000
        await killed_when(lambda: server.ships_of_frame("FRAME_SHUTTLE"), run_expand, run, hooks(server, store),
                          server)
