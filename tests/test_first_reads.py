"""`CacheReader.first_reads`: many systems at once, leaving out those whose waypoints are not all cached."""
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from runtime.cache import CacheReader, waypoints_list_key
from runtime.cache_tables import ListSnapshotRow, MarketRow, WaypointRow, WaypointTraitRow
from runtime.db import create_all
from runtime.store import StateStore

NOW = datetime(2026, 1, 1, tzinfo=UTC)


def add_system(session: Session, system: str, priced: bool, missing: bool = False) -> None:
    market, rock = f"{system}-M", f"{system}-R"
    members = f'["{market}", "{rock}"]'
    session.add(ListSnapshotRow(key=waypoints_list_key(system), base=waypoints_list_key(system), total=2,
                                members=members, fetched_at=NOW))
    for symbol in [market] if missing else [market, rock]:
        session.add(WaypointRow(symbol=symbol, system=system, type="PLANET", x=0, y=0, data="{}", fetched_at=NOW))
    session.add(WaypointTraitRow(waypoint=market, trait="MARKETPLACE", system=system))
    session.add(MarketRow(symbol=market, system=system, data="{}", fetched_at=NOW,
                          prices_at=NOW if priced else None))


def test_many_systems_at_once():
    engine = StateStore.in_memory().engine
    create_all(engine)
    with Session(engine) as session, session.begin():
        add_system(session, "X1-A", priced=True)
        add_system(session, "X1-B", priced=False)
        add_system(session, "X1-C", priced=True, missing=True)
    reader = CacheReader(engine)
    found = reader.first_reads(["X1-A", "X1-B", "X1-C", "X1-D"])
    assert sorted(found) == ["X1-A", "X1-B"]
    assert found["X1-A"].complete and found["X1-A"].markets == 1
    assert found["X1-B"].unread_markets == ["X1-B-M"] and not found["X1-B"].complete
    assert reader.first_read("X1-C") is None
