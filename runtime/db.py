"""
One SQLAlchemy engine, two schemas:

- `runtime` (RuntimeBase): actors, leases, and future control tables. The source of truth; never rebuildable.
- `cache` (CacheBase): copies of game data (ships, waypoints, markets, ...). Rebuildable from the API at any time.

Declare a table by subclassing the matching base; the base sets the schema:

    class MarketRow(CacheBase):
        __tablename__ = "markets"
        symbol: Mapped[str] = mapped_column(String, primary_key=True)
        ...

Import the module that declares it before the StateStore is created (its `create_all()` creates every table known
to both bases), or call `create_all(store.engine)` again afterwards: it is idempotent. Open sessions on
`store.engine` (it carries the schema mapping below), never on a fresh engine of your own.

On SQLite a schema is an ATTACHed database file: the `runtime` schema is the main file (`state.db`; the name
"runtime" is translated to the main database by `schema_translate_map`) and `cache` is `state.cache.db`, attached
as `cache` on every new connection. On Postgres both are real schemas and nothing is translated.

SQLite in WAL mode does not make a transaction that writes both files atomic across them (each file commits on its
own). That is fine as long as no transaction needs both: the cache is rebuildable, and runtime writes (actor states
and their leases) only touch the main file.
"""
from pathlib import Path
from typing import Any

from sqlalchemy import MetaData, create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import StaticPool

RUNTIME_SCHEMA = "runtime"
CACHE_SCHEMA = "cache"


class RuntimeBase(DeclarativeBase):
    metadata = MetaData(schema=RUNTIME_SCHEMA)


class CacheBase(DeclarativeBase):
    metadata = MetaData(schema=CACHE_SCHEMA)


def cache_path(path: str | Path) -> Path:
    """`state.db` -> `state.cache.db`: the file the cache schema lives in, next to the main file."""
    path = Path(path)
    return path.with_name(f"{path.stem}.cache{path.suffix or '.db'}")


def sqlite_engine(path: str | Path = "state.db") -> Engine:
    """SQLite in WAL mode: the runtime schema in `path`, the cache schema attached from `cache_path(path)`."""
    engine = create_engine(f"sqlite:///{path}")
    cache_file = str(cache_path(path))
    event.listen(engine, "connect", lambda dbapi_connection, _record: _attach_cache(dbapi_connection, cache_file))
    return _translated(engine)


def _attach_cache(dbapi_connection: Any, cache_file: str) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("ATTACH DATABASE ? AS " + CACHE_SCHEMA, (cache_file,))
    for schema in ("main", CACHE_SCHEMA):
        cursor.execute(f"PRAGMA {schema}.journal_mode=WAL")
        cursor.execute(f"PRAGMA {schema}.synchronous=NORMAL")
    cursor.close()


def memory_engine() -> Engine:
    """A private in-memory database with an in-memory cache schema attached, for tests (one shared connection)."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record):
        dbapi_connection.execute(f"ATTACH DATABASE ':memory:' AS {CACHE_SCHEMA}")

    return _translated(engine)


def _translated(engine: Engine) -> Engine:
    """On SQLite the runtime schema is the main database file."""
    if engine.dialect.name == "sqlite":
        return engine.execution_options(schema_translate_map={RUNTIME_SCHEMA: None})
    return engine


def create_all(engine: Engine) -> None:
    """Create the schemas (where they are real) and every table declared on both bases so far. Idempotent."""
    if engine.dialect.name != "sqlite":
        with engine.begin() as connection:
            for schema in (RUNTIME_SCHEMA, CACHE_SCHEMA):
                connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
    RuntimeBase.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)
