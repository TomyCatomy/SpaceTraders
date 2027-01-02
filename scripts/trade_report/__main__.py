"""`python -m scripts.trade_report --help` (from the repository root): trade data, summary and charts for a window."""
import argparse
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from scripts.trade_report.model import Window, parse_time
from scripts.trade_report.report import build


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.trade_report", description=__doc__)
    p.add_argument("--run-dir", type=Path, default=Path("."), help="where the database and haul.json are")
    p.add_argument("--db", type=Path, help="cache database (default: agent.cache.db or state.cache.db in --run-dir)")
    p.add_argument("--haul", type=Path, help="the hauler's report (default: haul.json in --run-dir, if there)")
    p.add_argument("--hours", type=float, default=24.0, help="the last this many hours (default %(default)s)")
    p.add_argument("--since", type=parse_time, help="UTC, e.g. 2026-12-26T06:00 (instead of --hours)")
    p.add_argument("--until", type=parse_time, help="UTC (default: now)")
    p.add_argument("--bucket", type=float, help="hours per time bucket (default: at most 24 buckets)")
    p.add_argument("--out", type=Path, help="output directory (default: trade-report/<until>)")
    return p


def cache_db(run_dir: Path) -> Path:
    for name in ("agent.cache.db", "state.cache.db"):
        if (run_dir / name).is_file():
            return run_dir / name
    found = sorted(run_dir.glob("*.cache.db"))
    if len(found) == 1:
        return found[0]
    raise FileNotFoundError(f"no cache database (or several) in {run_dir}: give --db")


def main(argv: list[str] | None = None) -> int:
    p = parser()
    args = p.parse_args(argv)
    until = args.until or datetime.now(UTC)
    since = args.since or until - timedelta(hours=args.hours)
    if since >= until:
        p.error("the window is empty: --since must be before --until")
    if args.bucket is not None and args.bucket <= 0:
        p.error("--bucket must be positive")
    try:
        db = args.db or cache_db(args.run_dir)
    except FileNotFoundError as error:
        p.error(str(error))
    haul = args.haul or args.run_dir / "haul.json"
    if args.haul and not haul.is_file():
        p.error(f"no such file: {haul}")
    out = args.out or Path("trade-report") / f"{until:%Y%m%dT%H%M}"
    build(db, haul if haul.is_file() else None, Window.of(since, until, args.bucket), out)
    print(f"wrote {out.resolve()}: read summary.md, then the PNGs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
