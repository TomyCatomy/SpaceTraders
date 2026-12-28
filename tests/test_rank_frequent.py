"""The boost of the markets our trading ships use: visits, the factor, the ledger read and the live settings."""
from datetime import UTC, datetime, timedelta

import pytest
from support.hq import running_hq

from actors.market_rank import CacheSource, Market, RankWeights, boost, released, scores, visits
from hq.ranking import Ranker
from runtime.cache_tables import LedgerRow, ShipRow
from runtime.store import StateStore

NOW = datetime(2026, 1, 1, tzinfo=UTC)
W = RankWeights()


def at(minutes: float) -> datetime:
    return NOW - timedelta(minutes=minutes)


def test_a_visits_batches_count_once():
    trades = [("S1", "M", at(60)), ("S1", "M", at(59)), ("S1", "M", at(30)), ("S2", "M", at(59)), ("S1", "N", at(59))]
    assert visits(trades, W) == {"M": 3, "N": 1}


def test_the_boost_saturates_and_never_lowers():
    assert [boost(n, W) for n in (0, 1, 3, 30)] == [1, pytest.approx(1 + 0.25 / 3), 1.25, 1.25]
    assert boost(30, RankWeights(frequent_boost=0)) == 1


def test_a_used_market_scores_higher_and_others_as_before():
    markets = [Market(m, "S", at(300), False) for m in ("A", "B")]
    half = {"A": 0.5, "B": 0.5}  # 80 min: under the cap, so the boost shows
    plain = scores(markets, half, {"S": 0}, None, NOW, W)
    found = scores(markets, half, {"S": 0}, None, NOW, W, {"A": 3})
    assert found == {"A": pytest.approx(plain["A"] * 1.25), "B": plain["B"]}
    # never under the floor, however much it is used
    assert scores([Market("A", "S", at(39), False)], {"A": 1.0}, {"S": 0}, None, NOW, W, {"A": 3}) == {}


@pytest.mark.parametrize("field, value", [("frequent_boost", -0.1), ("frequent_hours", 0), ("frequent_visits", 0)])
def test_bad_settings_are_refused(field, value):
    with pytest.raises(ValueError):
        RankWeights.from_dict({field: value})


def test_only_recent_cargo_trades_of_trading_ships_are_visits():
    from sqlalchemy.orm import Session

    from runtime.db import create_all

    store = StateStore.in_memory()
    create_all(store.engine)
    rows = [("BIG", "PURCHASE", "IRON", "A", 10), ("BIG", "SELL", "IRON", "B", 20), ("BIG", "PURCHASE", "FUEL", "C", 5),
            ("SMALL", "SELL", "IRON", "D", 5), ("BIG", "SELL", "IRON", "E", 7 * 60), ("BIG", "JUMP", "X", "F", 5)]
    with Session(store.engine) as session, session.begin():
        for symbol, cargo in (("BIG", 40), ("SMALL", 15)):
            data = f'{{"engine": {{"speed": 9}}, "cargo": {{"capacity": {cargo}}}}}'
            session.add(ShipRow(symbol=symbol, system="S", waypoint="A", status="DOCKED", data=data, fetched_at=NOW,
                                read_at=NOW, nav_at=NOW, fuel_at=NOW, cargo_at=NOW, cooldown_at=NOW))
        for i, (ship, kind, good, market, age) in enumerate(rows):
            session.add(LedgerRow(key=str(i), at=at(age), kind=kind, amount=1, ship=ship, good=good, waypoint=market))
    source = CacheSource(store.engine, 40)
    assert source.read(NOW, W).visits == {"A": 1, "B": 1}
    assert source.read(NOW, RankWeights(frequent_boost=0)).visits == {}


async def test_settings_change_while_running_and_survive_a_restart():
    async with running_hq() as hq:
        assert (await hq.http.put("/scouting/ranking/settings", json={})).status_code == 503
        ranker = Ranker(hq.cache.engine, hq.supervisor, hq.server.clock, RankWeights(frequent_hours=2))
        hq.app.state.hq.ranking = ranker
        body = (await hq.http.put("/scouting/ranking/settings", json={"frequent_boost": 0})).json()
        assert (body["frequent_boost"], body["frequent_hours"]) == (0, 2)
        again = Ranker(hq.cache.engine, hq.supervisor, hq.server.clock)
        assert again.weights.frequent_boost == 0
        await hq.http.put("/scouting/ranking/settings", json={})
        assert ranker.weights.frequent_boost == 0.25
        assert (await hq.http.put("/scouting/ranking/settings", json={"jump_half": 1})).status_code == 422


async def test_the_stations_filled_at_once_change_while_running():
    async with running_hq() as hq:
        ranker = Ranker(hq.cache.engine, hq.supervisor, hq.server.clock)
        hq.app.state.hq.ranking = ranker
        stations = [f"M{i}" for i in range(150)]
        assert len(released(stations, set(), ranker.weights)) == 100
        await hq.http.put("/scouting/ranking/settings", json={"stations_pending": 3})
        ranker.reload()  # as every addition does: the stored float comes back a whole number
        assert released(stations, set(), ranker.weights) == stations[:3]
        await hq.http.put("/scouting/ranking/settings", json={})
        assert ranker.weights.stations_pending == 100
