import sqlite3
from datetime import UTC, datetime

from sqlalchemy import String, inspect
from sqlalchemy.orm import Mapped, Session, mapped_column

from actors.navigate import NavigateState
from actors.travel import TravelState
from harness.crash import make_api
from harness.fake_server import FakeServer
from runtime import db
from runtime.actor import StepContext
from runtime.cache_tables import ShipRow
from runtime.leases import ship_lease
from runtime.state import Status
from runtime.store import StateStore
from runtime.supervisor import Supervisor


class _ScratchRow(db.CacheBase):
    """A cache table declared the way the cache workstream will declare theirs."""
    __tablename__ = "test_scratch"
    key: Mapped[str] = mapped_column(String, primary_key=True)


def test_sqlite_keeps_runtime_tables_in_the_main_file_and_cache_tables_in_the_attached_one(tmp_path):
    path = tmp_path / "state.db"
    store = StateStore.sqlite(path)
    store.save(NavigateState(ship="SHIP-1", dest="X1-TEST-B2"))
    with Session(store.engine) as session, session.begin():
        session.add(_ScratchRow(key="k"))
    store.engine.dispose()

    assert db.cache_path(path) == tmp_path / "state.cache.db"
    main = {r[0] for r in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cache = {r[0] for r in sqlite3.connect(db.cache_path(path)).execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"actors", "leases"} <= main and not main & {"ships", "test_scratch"}
    assert {"ships", "test_scratch"} <= cache and not cache & {"actors", "leases"}

    reopened = StateStore.sqlite(path)  # every new connection attaches the cache again
    assert [s.ship for s in reopened.load()] == ["SHIP-1"]
    with Session(reopened.engine) as session:
        assert session.get(_ScratchRow, "k") is not None


def test_in_memory_store_has_both_schemas():
    store = StateStore.in_memory()
    inspector = inspect(store.engine)
    assert {"actors", "leases"} <= set(inspector.get_table_names())
    assert {"ships", "test_scratch"} <= set(inspector.get_table_names(schema=db.CACHE_SCHEMA))


def test_lease_rows_follow_the_stored_state():
    store = StateStore.in_memory()
    trip = TravelState(ship="SHIP-1", dest="X1-TEST-D4")
    store.save(trip)
    assert store.leases() == {ship_lease("SHIP-1"): [trip.actor_id]}
    trip.status = Status.DONE
    store.save(trip)
    assert store.leases() == {}
    other = NavigateState(ship="SHIP-2", dest="X1-TEST-B2")
    store.save(other)
    store.delete(other.actor_id)
    assert store.leases() == {}


async def test_stored_leases_match_the_lease_table_at_every_step():
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-B2", 30, 40)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    store = StateStore.in_memory()
    seen = []
    async with Supervisor(StepContext(make_api(server.transport()), server.clock), store) as supervisor:
        server.on_request = lambda _call: seen.append((store.leases(), supervisor.leases.snapshot()))
        trip = TravelState(ship="SHIP-1", dest="X1-TEST-B2")
        supervisor.add(trip)
        await supervisor.wait(trip.actor_id)
    assert seen and all(stored == live == {ship_lease("SHIP-1"): [trip.actor_id]} for stored, live in seen)
    assert store.leases() == {}


def test_lease_holders_with_ships_joins_the_cache():
    store = StateStore.in_memory()
    cached, uncached = NavigateState(ship="SHIP-1", dest="X1-TEST-B2"), TravelState(ship="SHIP-2", dest="X1-TEST-A1")
    store.save_many([cached, uncached])
    now = datetime.now(UTC)
    with Session(store.engine) as session, session.begin():
        session.add(ShipRow(symbol="SHIP-1", data='{"symbol": "SHIP-1"}', fetched_at=now))
        session.add(ShipRow(symbol="SHIP-9", data='{"symbol": "SHIP-9"}', fetched_at=now))  # not leased
    rows = store.lease_holders_with_ships()
    assert [(r.ship, r.actor_id, r.actor_kind) for r in rows] == [("SHIP-1", cached.actor_id, "navigate"),
                                                                  ("SHIP-2", uncached.actor_id, "travel")]
    assert rows[0].cached.data == '{"symbol": "SHIP-1"}' and rows[1].cached is None
