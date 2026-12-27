"""`python -m scripts.haul --help` (from the repository root): haul between systems with the freighters of a running
HQ. Run the same command again to resume."""
import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from scripts.common.cli import stop_on_signals
from scripts.common.haul.budget import HaulBudget
from scripts.common.haul.config import HaulConfig
from scripts.common.haul.fleet import give_back
from scripts.common.haul.hq import HaulHq
from scripts.common.haul.record import load, save
from scripts.common.haul.service import HaulService, lock

log = logging.getLogger("haul")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.haul", description=__doc__)
    p.add_argument("--hq", metavar="URL", required=True, help="the running HQ, e.g. http://127.0.0.1:8000")
    p.add_argument("--report", type=Path, default=Path("haul.json"),
                   help="JSON report, also the resume record (default %(default)s; a .md summary goes next to it)")
    p.add_argument("--config", type=Path, help="JSON object overriding HaulConfig fields; read again every tick")
    p.add_argument("--release", action="store_true",
                   help="stop the script first; give the ships it holds back to automation and end")
    p.add_argument("--log-level", default="INFO")
    return p


def settings(path: Path | None) -> Callable[[], HaulConfig]:
    """The config file read on each call; a broken edit keeps the last good one."""
    last = [HaulConfig()]

    def read() -> HaulConfig:
        if path is None:
            return last[0]
        try:
            last[0] = HaulConfig.from_dict(json.loads(path.read_text()))
        except (OSError, ValueError, TypeError) as error:
            log.warning("config %s not read, keeping the last: %s", path, error)
        return last[0]

    return read


async def release(hq: HaulHq, args: argparse.Namespace) -> None:
    now = datetime.now(UTC)
    state = load(args.report, now)
    released = await give_back(hq, await hq.ships(), state.taken, set(state.legs))
    await HaulBudget(hq).remove()
    state.budget = 0
    save(state, args.report, now)
    print(f"haul: released {', '.join(released) or 'nothing'}; still on a leg: {', '.join(state.legs) or 'none'}")


async def run(args: argparse.Namespace) -> None:
    hq = HaulHq(args.hq)
    try:
        if not args.release:
            service = HaulService(hq, args.report, settings(args.config), lambda: datetime.now(UTC))
            await service.run(asyncio.Event())
        elif handle := lock(args.report):
            with handle:
                await release(hq, args)
        else:
            print(f"haul: another hauler runs on {args.report}: stop it first", file=sys.stderr)
    finally:
        await hq.close()


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    stop_on_signals()
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("haul: interrupted; run the same command again to resume", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
