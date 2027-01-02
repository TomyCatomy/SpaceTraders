"""`python -m scripts.startup --help` (from the repository root): register a new agent and run it until the home jump
gate is complete. The token goes to --token-file and is never printed. Run the same command again to resume."""
import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from scripts.common.cli import stop_on_signals
from scripts.common.serve import parse_bind
from scripts.startup.app import RunHooks, StartupOptions, register, run_startup
from scripts.startup.config import StartupConfig
from scripts.startup.register import (
    ACCOUNT_TOKEN_VARIABLE,
    API_BASE_URL,
    RegistrationError,
    account_token,
)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m scripts.startup", description=__doc__)
    p.add_argument("--symbol", required=True, help="the new agent's symbol (3-14 characters)")
    p.add_argument("--faction", required=True, help="starting faction, e.g. COSMIC")
    p.add_argument("--token-file", required=True, type=Path,
                   help="where the agent token is saved (0600; created on the first run, read on later runs)")
    p.add_argument("--target-credits", type=int, help=argparse.SUPPRESS)  # gone; old resume commands still pass it
    p.add_argument("--db", type=Path, help="the run's database (default startup-<SYMBOL>.db; one process per db)")
    p.add_argument("--report", type=Path, help="JSON report, also the resume record (default startup-<SYMBOL>.json; "
                                               "a .md summary goes next to it)")
    p.add_argument("--config", type=Path, help="JSON object overriding StartupConfig fields (startup/config.py)")
    p.add_argument("--account-token-file", help=f"account token for registering (else ${ACCOUNT_TOKEN_VARIABLE}, "
                                                f"else that key in --env-file)")
    p.add_argument("--env-file", default=".env", help="dotenv file read for the account token (default .env)")
    p.add_argument("--hq", metavar="URL", help="drive an HQ that already runs (with this agent's token)")
    p.add_argument("--register-only", action="store_true", help="register the agent (once), save its token, and end")
    p.add_argument("--serve-hq", metavar="[HOST:]PORT", help="also serve HQ's HTTP API (what the MCP server talks to) "
                   "on this run's runtime; local hosts only (default 127.0.0.1), no authentication; off by default")
    p.add_argument("--base-url", default=API_BASE_URL, help="the game API to play on (a compatible test server; "
                   "default %(default)s)")
    p.add_argument("--log-level", default="INFO")
    return p


def options(args: argparse.Namespace) -> StartupOptions:
    symbol = args.symbol.upper()
    overrides = json.loads(args.config.read_text()) if args.config else {}
    config = StartupConfig.from_dict(overrides)
    return StartupOptions(symbol=symbol, faction=args.faction.upper(), token_file=args.token_file,
                          db=args.db or Path(f"startup-{symbol}.db"),
                          report=args.report or Path(f"startup-{symbol}.json"),
                          config=config, account_token=account_token(args.account_token_file, args.env_file),
                          serve_hq=parse_bind(args.serve_hq) if args.serve_hq else None, hq_url=args.hq)


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    run = options(args)
    if args.target_credits is not None:
        logging.getLogger("startup").warning("--target-credits is ignored: the run ends when the gate is complete")
    stop_on_signals()
    try:
        if args.register_only:
            asyncio.run(register(run, RunHooks(base_url=args.base_url)))
            return 0
        progress = asyncio.run(run_startup(run, RunHooks(base_url=args.base_url)))
    except RegistrationError as error:
        print(f"startup: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(f"startup: interrupted; run the same command again to resume (report {run.report})", file=sys.stderr)
        return 130
    print(f"startup: {progress.agent} done: phase {progress.phase}, report {run.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
