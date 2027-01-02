"""`python -m scripts.supervise --help` (from the repository root): run a whole game until the server resets. Run the
same command again to resume."""
import argparse
import asyncio
import fcntl
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

from scripts.common.cli import stop_on_signals
from scripts.common.earning.reset import GAME_URL, next_reset
from scripts.common.progress import load_record
from scripts.supervise.plan import Options
from scripts.supervise.record import SuperviseRecord
from scripts.supervise.run import Orchestrator


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.supervise", description=__doc__)
    p.add_argument("--symbol", required=True)
    p.add_argument("--faction", required=True)
    p.add_argument("--token-file", required=True, type=Path)
    p.add_argument("--dir", type=Path, help="databases, reports and logs (default run-<SYMBOL>/)")
    p.add_argument("--port", type=int, default=8000, help="HQ's port on 127.0.0.1")
    p.add_argument("--base-url", help="the game API to play on (a compatible test server)")
    p.add_argument("--startup-config", type=Path)
    p.add_argument("--expand-config", type=Path)
    p.add_argument("--account-token-file", type=Path, help="else as scripts.startup reads it")
    p.add_argument("--env-file", default=".env")
    p.add_argument("--log-level", default="INFO")
    return p


def options(args: argparse.Namespace) -> Options:
    symbol = args.symbol.upper()

    def absolute(path: Path | None) -> Path | None:
        return None if path is None else path.resolve()
    return Options(symbol=symbol, faction=args.faction.upper(), token_file=args.token_file.resolve(),
                   directory=(args.dir or Path(f"run-{symbol}")).resolve(), port=args.port, base_url=args.base_url,
                   startup_config=absolute(args.startup_config), expand_config=absolute(args.expand_config),
                   account_token_file=absolute(args.account_token_file),
                   env_file=str(Path(args.env_file).resolve()))


async def supervise(o: Options) -> None:
    record = load_record(SuperviseRecord, o.path("supervise.json")) or SuperviseRecord(agent=o.symbol)
    if record.agent != o.symbol:
        raise RuntimeError(f"{o.path('supervise.json')} is the run of {record.agent}")
    record.reset_at = record.reset_at or await next_reset(o.base_url or GAME_URL)
    record.started_at = record.started_at or datetime.now(UTC)
    record.runs += 1
    await Orchestrator(o, record, lambda: datetime.now(UTC)).run()


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    stop_on_signals()
    o = options(args)
    o.directory.mkdir(parents=True, exist_ok=True)
    with o.path("supervise.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print(f"supervise: another supervisor runs in {o.directory}", file=sys.stderr)
            return 2
        try:
            asyncio.run(supervise(o))
        except RuntimeError as error:
            print(f"supervise: {error}", file=sys.stderr)
            return 2
        except KeyboardInterrupt:
            print("supervise: stopped, its processes too; run the same command again to resume", file=sys.stderr)
            return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
