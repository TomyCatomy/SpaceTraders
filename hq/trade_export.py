"""`python -m hq.trade_export --db state.db --out trades.json`: the trade log of a database as JSON, offline.

For analysis scripts, which import nothing of the runtime. Run it on a **copy**: it reads `<name>.cache.db`, and
opening a database sets its journal mode. Trades planned or being bought by running actors are not in it.
"""
import argparse
import json
from pathlib import Path

from hq.trade_reads import cached_holds, trade_rows
from runtime.cache import CacheReader
from runtime.db import cache_path, sqlite_engine
from runtime.trades import trade_log


def export(db: Path, out: Path) -> int:
    if not cache_path(db).is_file():
        raise FileNotFoundError(cache_path(db))
    reader = CacheReader(sqlite_engine(db))
    try:
        book = trade_log(trade_rows(reader), cached_holds(reader), [])
    finally:
        reader.engine.dispose()
    out.write_text(json.dumps([t.model_dump(mode="json") for t in book]))
    return len(book)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m hq.trade_export", description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="the database copy (HQ_DB); <name>.cache.db beside it")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    export(args.db, args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
