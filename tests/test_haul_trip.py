"""Each haul records its plan and its actuals, and the gap between them splits by cause."""
import json
from datetime import UTC, datetime

from support.explore import market
from support.haul import FREIGHTER, A, H, controller, haul_hq, server, ticking

from scripts.common.api import LedgerEntry
from scripts.common.haul import load_record
from scripts.common.haul.gap import CAUSES, gaps
from scripts.common.haul.record import Haul, save
from scripts.common.haul.trip import Actual, Deal, GoodPlan, LegPlan
from scripts.haul.gap import main

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def _row(kind: str, good: str, units: int, amount: int) -> LedgerEntry:
    return LedgerEntry(at=NOW, kind=kind, amount=amount, ship="F1", good=good, units=units, waypoint=None,
                       actor_id=None, actor_kind=None)


def _haul(**fields) -> Haul:
    return Haul(ship="F1", buy="X1-A-M", sell="X1-H-M", goods=["IRON"], expected=0, actual=0, requests=0,
                started_at=NOW, finished_at=NOW, **fields)


def test_ledger_rows_are_split_into_trades_jumps_and_fuel():
    got = Actual()
    got.add([_row("PURCHASE", "IRON", 10, -1000), _row("PURCHASE", "IRON", 10, -1100), _row("SELL", "IRON", 20, 4000),
             _row("PURCHASE", "FUEL", 2, -150), _row("JUMP", "ANTIMATTER", 1, -5000)])

    assert got.bought == {"IRON": Deal(units=20, money=2100)} and got.sold == {"IRON": Deal(units=20, money=4000)}
    assert (got.jumps, got.jump_spend, got.fuel_spend) == (1, 5000, 150)


def test_the_gap_by_cause_adds_up_to_actual_less_expected():
    plan = LegPlan(goods={"IRON": GoodPlan(units=100, buy=10, sell=30)}, jumps=1, jump_cost=500, seconds=60)
    traded = Actual(bought={"IRON": Deal(units=80, money=960)}, sold={"IRON": Deal(units=80, money=2000),
                    "GOLD": Deal(units=1, money=7)}, jumps=2, jump_spend=900, fuel_spend=40)

    found = gaps(_haul(plan=plan, traded=traded))

    assert [found[c] for c in CAUSES] == [-160, -400, -400, -400, -40, 7]
    assert sum(found.values()) == (2007 - 960 - 900 - 40) - (100 * 30 - 100 * 10 - 500)


async def test_a_haul_records_what_it_assumed_and_what_happened(tmp_path, capsys):
    found = server()
    async with haul_hq(found) as hq:
        script = controller(hq, found, tmp_path)
        await ticking(script, lambda: script.state.hauls)

    haul = load_record(tmp_path / "haul.json", NOW).hauls[0]
    plan, got = haul.plan, haul.traded
    iron = plan.goods["IRON"]
    assert (haul.ship, haul.buy, haul.sell) == (FREIGHTER, market(A), market(H))
    assert (iron.buy_read, iron.sell_read) == (100, 400) and iron.buy >= 100 and iron.sell <= 400
    assert iron.buy_age >= 0 and iron.sell_age >= 0 and plan.seconds > 0
    assert plan.jumps == got.jumps == 2 and plan.jump_cost > 0 and plan.fuel_cost == 0
    assert got.sold["IRON"].units == got.bought["IRON"].units > 0
    assert haul.actual == (sum(d.money for d in got.sold.values()) - sum(d.money for d in got.bought.values())
                           - got.jump_spend - got.fuel_spend)
    assert [p.goods["IRON"].buy for p in haul.sale_plans] == [None]
    assert abs(sum(gaps(haul).values()) - (haul.actual - haul.expected)) < 10

    assert main([str(tmp_path / "haul.json"), "--each"]) == 0
    out = capsys.readouterr().out
    assert "1 hauls with a plan" in out and "sell price" in out and FREIGHTER in out


async def test_records_and_legs_saved_without_the_new_fields_still_load_and_finish(tmp_path):
    found = server()
    async with haul_hq(found) as hq:
        first = controller(hq, found, tmp_path)
        await ticking(first, lambda: first.state.legs)
        first.state.legs[FREIGHTER].plan = None  # as an older script saved it
        first.state.hauls = [_haul()]
        save(first.state, first.path, NOW)
        saved = json.loads(first.path.read_text())
        for entry in [*saved["hauls"], *saved["legs"].values()]:
            for field in ("plan", "sale_plans", "traded"):
                entry.pop(field, None)
        first.path.write_text(json.dumps(saved))

        second = controller(hq, found, tmp_path)
        assert second.state.hauls[0].plan is None and second.state.hauls[0].traded is None
        await ticking(second, lambda: len(second.state.hauls) > 1)

    assert second.state.hauls[1].plan is None and second.state.hauls[1].actual > 0
