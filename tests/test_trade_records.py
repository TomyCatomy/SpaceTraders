"""Trade records: market and shipyard reads append their transactions once, to old databases too."""
from datetime import UTC, datetime, timedelta

from sqlalchemy import inspect, text
from support.hq import running_hq

from models.systems.market import Market, Transaction
from models.systems.shipyard import Shipyard, ShipyardTransaction
from runtime.cache import CacheReader, SqlFetchCache
from runtime.store import StateStore

T0 = datetime(2026, 1, 1, tzinfo=UTC)
WP = "X1-AB1-C1"


def sale(ship, minutes, good="IRON_ORE", waypoint=WP):
    return Transaction(waypointSymbol=waypoint, shipSymbol=ship, tradeSymbol=good, type="SELL", units=10,
                       pricePerUnit=5, totalPrice=50, timestamp=T0 + timedelta(minutes=minutes))


def market(*transactions):
    return Market(symbol=WP, exports=[], imports=[], exchange=[], transactions=list(transactions))


def shipyard():
    bought = ShipyardTransaction(waypointSymbol="X1-AB1-Y1", shipSymbol="SHIP_PROBE", shipType="SHIP_PROBE",
                                 price=900, agentSymbol="OTHER", timestamp=T0 + timedelta(minutes=5))
    return Shipyard(symbol="X1-AB1-Y1", shipTypes=[], modificationsFee=0, transactions=[bought])


def read(cache, at_minutes, *transactions):
    cache.note_market("X1-AB1", market(*transactions), T0 + timedelta(minutes=at_minutes))


def test_rereads_add_only_new_records_and_older_reads_keep_theirs(tmp_path):
    cache = SqlFetchCache(StateStore.sqlite(tmp_path / "state.db").engine)
    read(cache, 10, sale("BOB-A-1", 1), sale("BOB-A-1", 1, good="GOLD"))
    read(cache, 20, sale("BOB-A-1", 1), sale("AMY-2", 2))
    read(cache, 0, sale("AMY-3", 0))  # older than the stored read: its records are still history
    records = cache.reader.trade_records()
    assert [(r.ship, r.good) for r in records[:1]] == [("AMY-2", "IRON_ORE")]
    assert len(records) == 4 and {r.agent for r in records} == {"BOB-A", "AMY"}
    assert records[0].system == "X1-AB1" and records[0].at == T0 + timedelta(minutes=2)


def test_an_existing_database_gets_the_table_and_is_seeded_from_cached_reads(tmp_path):
    path = tmp_path / "state.db"
    old = StateStore.sqlite(path)
    cache = SqlFetchCache(old.engine)
    read(cache, 10, sale("AMY-2", 2))
    with cache.engine.begin() as connection:
        connection.execute(text("INSERT INTO cache.shipyards (symbol, system, data, fetched_at) "
                                "VALUES ('X1-AB1-Y1', 'X1-AB1', :data, '2026-01-01 00:00:00')"),
                           {"data": shipyard().model_dump_json()})
        connection.execute(text("DROP TABLE cache.trade_records"))
    old.engine.dispose()
    engine = StateStore.sqlite(path).engine
    assert inspect(engine).has_table("trade_records", schema="cache")
    for _ in range(2):
        SqlFetchCache(engine)
    records = CacheReader(engine).trade_records()
    assert [(r.agent, r.ship, r.good, r.type) for r in records] == [
        ("OTHER", "", "SHIP_PROBE", "SHIP_PURCHASE"), ("AMY", "AMY-2", "IRON_ORE", "SELL")]


async def test_the_route_filters_and_says_when_it_cut():
    async with running_hq() as hq:
        cache = SqlFetchCache(hq.cache.engine)
        read(cache, 10, sale("AMY-2", 1), sale("BOB-1", 2), sale("AMY-3", 3, waypoint="X1-ZZ9-A1"))

        async def ships(**params):
            response = await hq.http.get("/trade-records", params=params)
            return [r["ship"] for r in response.json()], response.headers["x-cut"]

        assert await ships() == (["AMY-3", "BOB-1", "AMY-2"], "false")
        assert await ships(agent="AMY", system="X1-AB1") == (["AMY-2"], "false")
        assert await ships(ship="BOB-1") == (["BOB-1"], "false")
        assert await ships(since=(T0 + timedelta(minutes=2)).isoformat(), limit=1) == (["AMY-3"], "true")
        assert (await hq.http.get("/trade-records", params={"since": "2026-01-01T00:00:00"})).status_code == 422
