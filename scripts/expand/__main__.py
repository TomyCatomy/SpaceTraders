"""`python -m scripts.expand --help` (from the repository root): explore through the jump gates once the home gate is
complete. Run the same command again to resume."""
import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from scripts.common.api import HqUnavailable
from scripts.common.cli import stop_on_signals
from scripts.common.serve import parse_bind
from scripts.expand.app import ExpandError, ExpandHooks, ExpandOptions, run_expand
from scripts.expand.config import ExpandConfig


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.expand", description=__doc__)
    p.add_argument("--hq", metavar="URL", help="an HQ that already runs, e.g. http://127.0.0.1:8000")
    p.add_argument("--db", type=Path, help="else: start HQ on this database (the startup run's; one process per db)")
    p.add_argument("--token-file", type=Path, help="... with the agent token saved here")
    p.add_argument("--serve-hq", metavar="[HOST:]PORT", help="where the started HQ listens; local hosts only")
    p.add_argument("--report", type=Path, default=Path("expand.json"),
                   help="JSON report, also the resume record (default %(default)s; a .md summary goes next to it)")
    p.add_argument("--config", type=Path, help="JSON object overriding ExpandConfig fields (expand/config.py)")
    p.add_argument("--exit-when-explored", action="store_true",
                   help="with --db: stop once all is explored (default: keep HQ running and earning)")
    p.add_argument("--base-url", help="the game API to play on (a compatible test server)")
    p.add_argument("--log-level", default="INFO")
    return p


def options(args: argparse.Namespace) -> ExpandOptions:
    if args.hq is None and (args.db is None or args.token_file is None):
        raise ExpandError("give --hq URL, or --db with --token-file")
    if args.hq is None and not args.db.is_file():
        raise ExpandError(f"{args.db} does not exist: give the database the startup run used")
    overrides = json.loads(args.config.read_text()) if args.config else {}
    return ExpandOptions(report=args.report, hq_url=args.hq, db=args.db, token_file=args.token_file,
                         serve_hq=parse_bind(args.serve_hq) if args.serve_hq else None,
                         stay=args.hq is None and not args.exit_when_explored,
                         config=ExpandConfig.from_dict(overrides))


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop_on_signals()
    try:
        run = options(args)
        progress = asyncio.run(run_expand(run, ExpandHooks(base_url=args.base_url)))
    except (ExpandError, HqUnavailable) as error:
        print(f"expand: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("expand: interrupted; run the same command again to resume", file=sys.stderr)
        return 130
    print(f"expand: {progress.agent} explored {len(progress.systems)} systems, report {run.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
