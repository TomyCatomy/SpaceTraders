"""Private in-memory databases for tests, cheap to make: one dialect (so compiled statements are shared between them)
and a schema copied from a template instead of being created table by table."""
import sqlite3

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

_SCHEMAS = ("main", "cache")
_base: Engine | None = None
_template: tuple[int, list[bytes]] | None = None  # the number of declared tables it was made from, and the pages


def new_engine() -> Engine:
    """An empty database with `cache` attached, on one shared connection. Every engine uses the same dialect and
    compiled-statement cache as the first: a new engine would otherwise compile every statement again."""
    global _base
    if _base is None:
        _base = create_engine("sqlite://", poolclass=StaticPool)
        with _base.connect():  # initialises the dialect
            pass
    engine = Engine(StaticPool(_connect, dialect=_base.dialect), _base.dialect, _base.url)
    engine._compiled_cache = _base._compiled_cache
    return engine


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:", check_same_thread=False)
    connection.execute("ATTACH DATABASE ':memory:' AS cache")
    return connection


def copy_template(engine: Engine, tables: int) -> bool:
    """Fill `engine` with the kept template, if there is one for this many tables."""
    if _template is None or _template[0] != tables:
        return False
    with engine.connect() as connection:
        raw = connection.connection.driver_connection
        for schema, pages in zip(_SCHEMAS, _template[1], strict=True):
            raw.deserialize(pages, name=schema)
    return True


def keep_template(engine: Engine, tables: int) -> None:
    global _template
    with engine.connect() as connection:
        raw = connection.connection.driver_connection
        _template = (tables, [raw.serialize(name=schema) for schema in _SCHEMAS])
