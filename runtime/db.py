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

from sqlalchemy import MetaData, create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase

from runtime import db_memory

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
    """A private in-memory database (both schemas, every table declared so far), for tests (one shared connection)."""
    engine = _translated(db_memory.new_engine())
    tables = len(RuntimeBase.metadata.tables) + len(CacheBase.metadata.tables)
    if not db_memory.copy_template(engine, tables):
        create_all(engine)
        db_memory.keep_template(engine, tables)
    engine.memory_tables = tables  # create_all has nothing to do until another table is declared
    return engine


def _translated(engine: Engine) -> Engine:
    """On SQLite the runtime schema is the main database file."""
    if engine.dialect.name == "sqlite":
        return engine.execution_options(schema_translate_map={RUNTIME_SCHEMA: None})
    return engine


def create_all(engine: Engine) -> None:
    """Create the schemas (where they are real) and every table declared on both bases so far. Idempotent."""
    if getattr(engine, "memory_tables", None) == len(RuntimeBase.metadata.tables) + len(CacheBase.metadata.tables):
        return
    if engine.dialect.name != "sqlite":
        with engine.begin() as connection:
            for schema in (RUNTIME_SCHEMA, CACHE_SCHEMA):
                connection.execute(text(f"CREATE SCHEMA IF NOT EXISTS {schema}"))
    RuntimeBase.metadata.create_all(engine)
    CacheBase.metadata.create_all(engine)
    add_missing_columns(engine)


def add_missing_columns(engine: Engine) -> None:
    """`ALTER TABLE ... ADD COLUMN` for each nullable column a declared table lacks in an existing database (no other
    migration exists; the ledger cannot be rebuilt from the API, so a new column there must not need a new file)."""
    inspector = inspect(engine)
    for base in (RuntimeBase, CacheBase):
        for table in base.metadata.sorted_tables:
            if not inspector.has_table(table.name, schema=table.schema):
                continue
            have = {c["name"] for c in inspector.get_columns(table.name, schema=table.schema)}
            for column in table.columns:
                if column.name not in have and column.nullable and not column.primary_key:
                    _add_column(engine, table, column)


def _add_column(engine: Engine, table: Any, column: Any) -> None:
    schema = table.schema if engine.dialect.name != "sqlite" or table.schema != RUNTIME_SCHEMA else None
    name = f"{schema}.{table.name}" if schema else table.name
    kind = column.type.compile(dialect=engine.dialect)
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {name} ADD COLUMN {column.name} {kind}"))
        if column.index:
            index = f"ix_{table.name}_{column.name}"
            if engine.dialect.name == "sqlite":  # the schema qualifies the index, not the table
                index, name = (f"{schema}.{index}" if schema else index), table.name
            connection.execute(text(f"CREATE INDEX IF NOT EXISTS {index} ON {name} ({column.name})"))
