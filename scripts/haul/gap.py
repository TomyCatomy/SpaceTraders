"""`python -m scripts.haul.gap haul.json [--each]`: expected against actual by cause, offline (reads the file only)."""
import argparse
from datetime import UTC, datetime
from pathlib import Path

from scripts.common.haul import gap_report, load_record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m scripts.haul.gap", description=__doc__)
    parser.add_argument("report", type=Path, help="the hauler's haul.json")
    parser.add_argument("--each", action="store_true", help="a line per haul too")
    args = parser.parse_args(argv)
    if not args.report.is_file():
        parser.error(f"no such file: {args.report}")
    print(gap_report(load_record(args.report, datetime.now(UTC)).hauls, args.each))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
