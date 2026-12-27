"""Copy the live cache database (read-only) and load trades, hauls, the ledger and ship sizes from the copy."""
import json
import sqlite3
import subprocess
import sys
from pathlib import Path

from scripts.common.haul import load_record
from scripts.trade_report.model import FREIGHTER_CAPACITY, parse_time

ROOT = Path(__file__).resolve().parents[2]


def copy_db(source: Path, work: Path) -> Path:
    """A consistent copy at `<work>/copy.cache.db`; returns the main file name HQ's convention derives it from."""
    if not source.is_file():
        raise FileNotFoundError(source)
    reader = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)
    target = sqlite3.connect(work / "copy.cache.db")
    try:
        reader.backup(target)
    finally:
        target.close()
        reader.close()
    return work / "copy.db"


def trade_log(main: Path) -> list[dict]:
    """HQ's trade log of the copy (hq/trade_export.py)."""
    out = main.with_name("trades.json")
    subprocess.run([sys.executable, "-m", "hq.trade_export", "--db", str(main.resolve()), "--out", str(out.resolve())],
                   cwd=ROOT, check=True)
    return json.loads(out.read_text())


def query(main: Path, sql: str, *args) -> list[sqlite3.Row]:
    connection = sqlite3.connect(main.with_name("copy.cache.db"))
    connection.row_factory = sqlite3.Row
    try:
        return connection.execute(sql, args).fetchall()
    finally:
        connection.close()


def ledger(main: Path, window) -> list[dict]:
    """The window's rows. The ledger stores UTC as `YYYY-MM-DD HH:MM:SS.ffffff`, so text order is time order."""
    since, until = (t.strftime("%Y-%m-%d %H:%M:%S.%f") for t in (window.since, window.until))
    rows = query(main, "select at, kind, amount, ship, good, units, waypoint, actor_kind, source from ledger "
                 "where at >= ? and at < ? order by at, id", since, until)
    return [{**dict(row), "at": parse_time(row["at"])} for row in rows]


def freighters(main: Path) -> tuple[set[str], set[str]]:
    """(cached ships with a freighter's hold, every cached ship)."""
    rows = query(main, "select symbol, data from ships")
    large = {r["symbol"] for r in rows if json.loads(r["data"])["cargo"]["capacity"] >= FREIGHTER_CAPACITY}
    return large, {r["symbol"] for r in rows}


def haul_record(path: Path | None, now):
    """haul.json as the hauler's State (only read), or None."""
    return None if path is None else load_record(path, now)
