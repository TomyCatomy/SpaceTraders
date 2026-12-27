"""scripts/trade_report: a ledger, a ship cache and haul.json in, the summary, raw data and charts out."""
import json
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("matplotlib")

from hq import trade_export  # noqa: E402
from runtime.cache import SqlFetchCache  # noqa: E402
from runtime.db import create_all, sqlite_engine  # noqa: E402
from scripts.common.haul.record import Haul, State, save  # noqa: E402
from scripts.common.haul.trip import Actual, Deal  # noqa: E402
from scripts.trade_report.__main__ import main  # noqa: E402
from scripts.trade_report.model import Window  # noqa: E402

T0 = datetime(2026, 1, 2, 10, tzinfo=UTC)


def entry(minutes, kind, amount, ship, good=None, units=0, actor="multi_ship", source="trade"):
    return {"key": f"{minutes}:{kind}:{ship}:{good}:{amount}", "at": T0 + timedelta(minutes=minutes), "kind": kind,
            "amount": amount, "ship": ship, "good": good, "units": units, "waypoint": "X1-AA-B1",
            "actor_id": "op", "actor_kind": actor, "operation_id": "op", "source": source}


def run_dir(path):
    engine = sqlite_engine(path / "agent.db")
    create_all(engine)
    SqlFetchCache(engine).note_ledger([
        entry(1, "PURCHASE", -1000, "S-1", "IRON", 10), entry(9, "SELL", 1500, "S-1", "IRON", 10),
        entry(11, "PURCHASE", -900, "S-1", "GOLD", 10), entry(19, "SELL", 700, "S-1", "GOLD", 10),
        entry(20, "PURCHASE", -50, "S-1", "FUEL", 1, source="navigate"),
        entry(30, "PURCHASE", -5000, "F-1", "FOOD", 100, "sequence", "acquire_buy"),
        entry(35, "JUMP", -300, "F-1", "ANTIMATTER", 1, "sequence", "jump"),
        entry(50, "SELL", 9000, "F-1", "FOOD", 100, "sequence", "sell_cargo"),
        entry(60, "SHIP_PURCHASE", -2000, None, "SHIP_PROBE", 1, "buy_ships", "buy_ships"),
        entry(61, "CONTRACT", 400, None, None, 0, "contract_plan", "contract"),
        entry(-600, "SELL", 77, "S-1", "IRON", 1),
    ], T0)
    engine.dispose()
    haul = Haul(ship="F-1", buy="X1-AA-B1", sell="X1-CC-D1", goods=["FOOD"], expected=5000, actual=3700, requests=9,
                started_at=T0 + timedelta(minutes=29), finished_at=T0 + timedelta(minutes=51))
    save(State(started_at=T0, hauls=[haul]), path / "haul.json", T0)
    return path


def report(tmp_path, *extra):
    out = tmp_path / "out"
    assert main(["--run-dir", str(run_dir(tmp_path)), "--since", "2026-01-02T10:00", "--until",
                 "2026-01-02T12:00", "--out", str(out), *extra]) == 0
    return out


def test_report_counts_completed_trades_and_hauls_once(tmp_path):
    out = report(tmp_path)
    text = (out / "summary.md").read_text()
    assert "| shuttle pool | 2 | 300 |" in text  # +500 and -200
    assert "| freighter haul | 1 | 4k |" in text
    assert "| all | 3 | 4k |" in text
    assert "| **total** | **2k** |" in text  # 2350 of ledger rows in the window
    for name in ("trade pools | 300", "haul orders | 4k", "jumps | -300", "fuel | -50", "ship purchases | -2k",
                 "contracts | 400"):
        assert f"| {name} |" in text
    assert len(text.splitlines()) < 300
    for png in ("profit", "per_ship_hour", "ships", "credits", "hauls"):
        assert (out / f"{png}.png").read_bytes().startswith(b"\x89PNG")
    assert len((out / "trades.csv").read_text().splitlines()) == 4
    assert sorted(p.name for p in out.iterdir() if p.is_dir()) == []  # the database copy is gone


def test_report_reads_the_live_files_only(tmp_path):
    before = run_dir(tmp_path)
    stamps = {p.name: p.stat().st_mtime_ns for p in before.glob("*.db")}
    main(["--run-dir", str(before), "--since", "2026-01-02T10:00", "--until", "2026-01-02T12:00", "--out",
          str(tmp_path / "out")])
    assert {p.name: p.stat().st_mtime_ns for p in before.glob("*.db")} == stamps


def test_without_haul_json_the_summary_says_so(tmp_path):
    run = run_dir(tmp_path)
    (run / "haul.json").unlink()
    main(["--run-dir", str(run), "--since", "2026-01-02T10:00", "--until", "2026-01-02T12:00", "--out",
          str(tmp_path / "out")])
    assert "haul trips are NOT in any number" in (tmp_path / "out" / "summary.md").read_text()


def test_leftover_lots_are_listed_apart_until_sold(tmp_path):
    run = run_dir(tmp_path)
    lot = dict(ship="F-1", buy="X1-AA-B1", sell="", goods=["DRIVES"], expected=0, requests=0, started_at=T0,
               leftover=True)
    cost = {"DRIVES": Deal(units=14, money=511_000)}
    sold = Haul(**lot, actual=-200, finished_at=T0 + timedelta(minutes=90), traded=Actual(bought=cost))
    held = Haul(**lot, actual=-511_000, finished_at=T0, traded=Actual(bought=cost))
    trip = Haul(ship="F-1", buy="X1-AA-B1", sell="X1-CC-D1", goods=["FOOD"], expected=5000, actual=3700, requests=9,
                started_at=T0 + timedelta(minutes=29), finished_at=T0 + timedelta(minutes=51))
    save(State(started_at=T0, hauls=[trip, sold], carried={"F-1 DRIVES": held}), run / "haul.json", T0)
    main(["--run-dir", str(run), "--since", "2026-01-02T10:00", "--until", "2026-01-02T12:00", "--out",
          str(tmp_path / "out")])
    text = (tmp_path / "out" / "summary.md").read_text()
    assert "1 hauls, expected 5k, actual 4k" in text
    assert "1 leftover lots sold in the window, net -200" in text and "1 lots still unsold" in text
    assert "| F-1 | DRIVES | 14 | 511k | 01-02 10:00 |" in text
    assert "cost not recovered 511,000" in (run / "haul.md").read_text()


def test_the_trade_export_refuses_a_missing_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        trade_export.export(tmp_path / "none.db", tmp_path / "out.json")


def test_the_trade_export_writes_the_log(tmp_path):
    run_dir(tmp_path)
    out = tmp_path / "log.json"
    assert trade_export.main(["--db", str(tmp_path / "agent.db"), "--out", str(out)]) == 0
    assert [t["good"] for t in json.loads(out.read_text()) if t["stage"] == "completed"] == ["GOLD", "IRON"]


@pytest.mark.parametrize(("hours", "bucket"), [(2, 0.5), (24, 1), (48, 2), (168, 12)])
def test_the_bucket_keeps_the_table_short(hours, bucket):
    assert Window.of(T0, T0 + timedelta(hours=hours)).bucket == bucket
