"""Rounds too long for the target age leave out the markets least likely to give a trade, never for ever."""
from datetime import datetime, timedelta, timezone

from support.scout import world

from actors.fetch import FetchWaypointsState
from actors.scout import ScoutProbeState
from actors.scout.lean import round_spacing, skipped_markets
from actors.scout.value import market_values
from harness.crash import assert_crash_safe, run_actor
from harness.fake_server import FakeServer
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.cache.views import Cached, MarketView
from runtime.state import Status
from runtime.store import StateStore

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
S = "X1-S"


def good(symbol: str, price: int, volume: int = 10) -> dict:
    return {"symbol": symbol, "type": "EXCHANGE", "tradeVolume": volume, "supply": "MODERATE",
            "purchasePrice": price, "sellPrice": price}


def listed(*symbols: str) -> list[dict]:
    return [{"symbol": s, "name": s, "description": s} for s in symbols]


class Reader:
    """RICH/RICH2 earn 900 a unit of IRON, POOR/POOR2 10 of COPPER, FLAT/FLAT2 nothing; LONE pairs with nothing."""
    goods = {"RICH": good("IRON", 100), "RICH2": good("IRON", 1000), "POOR": good("COPPER", 100),
             "POOR2": good("COPPER", 110), "FLAT": good("ICE", 50), "FLAT2": good("ICE", 50),
             "LONE": good("FUEL", 70)}

    def __init__(self):
        self.ages = dict.fromkeys(self.goods, timedelta(minutes=50))

    def market(self, name: str) -> MarketView:
        traded = self.goods[name]
        sides = {side: [] for side in ("exports", "imports")}
        sides["exports" if name[-1] != "2" else "imports"] = listed(traded["symbol"])
        age = self.ages[name]
        market = Market(symbol=name, exchange=[], tradeGoods=None if age is None else [traded], **sides)
        return MarketView(market, NOW, None if age is None else NOW - age)

    def waypoints(self, system: str) -> Cached:
        return Cached([Waypoint(symbol=name, type="PLANET", systemSymbol=S, x=100 * i, y=0, orbitals=[],
                                traits=[{"symbol": "MARKETPLACE", "name": "m", "description": "m"}])
                       for i, name in enumerate(self.goods)], NOW)


def probe(minutes: float, **kwargs) -> ScoutProbeState:
    return ScoutProbeState(ship="P", system=S, markets=list(Reader.goods), reread=timedelta(minutes=minutes),
                           refresh=timedelta(minutes=minutes * 5 / 6), **kwargs)


def test_markets_rank_by_pairing_margin_and_volume():
    values = market_values(Reader(), list(Reader.goods))
    assert values["RICH"] > values["POOR"] > values["FLAT"] > values["LONE"]
    assert values["RICH2"] == values["RICH"]


def test_nothing_is_left_out_while_the_round_fits():
    assert skipped_markets(probe(600), Reader(), NOW) == []
    assert skipped_markets(probe(5).model_copy(update={"reread": None}), Reader(), NOW) == []


def test_the_least_promising_are_left_out_first():
    reader = Reader()
    assert skipped_markets(probe(53), reader, NOW) == ["LONE"]
    assert set(skipped_markets(probe(10), reader, NOW)) == {"POOR", "POOR2", "FLAT", "FLAT2", "LONE"}
    assert set(skipped_markets(probe(45, pace=3.0), reader, NOW)) >= {"FLAT", "FLAT2", "LONE"}


def test_never_read_markets_are_always_read_and_old_ones_one_a_round():
    reader = Reader()
    reader.ages["LONE"] = None
    assert "LONE" not in skipped_markets(probe(10), reader, NOW)
    reader.ages |= {"LONE": timedelta(hours=5), "FLAT": timedelta(hours=6)}
    skipped = skipped_markets(probe(45), reader, NOW)
    assert "FLAT" not in skipped  # the longest unread one is taken along
    reader.ages["FLAT"] = timedelta()  # read: the next one's turn
    assert "LONE" not in skipped_markets(probe(45), reader, NOW)


def test_a_lean_round_reads_no_more_often_than_a_full_one():
    reader, state = Reader(), probe(45)
    assert round_spacing(state, reader) == state.refresh
    state.skipped = skipped_markets(state, reader, NOW)
    assert state.refresh < round_spacing(state, reader) <= state.reread


async def test_a_probe_reads_a_left_out_market_less_often_and_is_crash_safe():
    def server() -> FakeServer:
        found = world()  # M4 is 300 off: its round trip does not fit in 2 minutes
        found.add_good("X1-TEST-M2", "COPPER", price=10)
        found.add_good("X1-TEST-M3", "COPPER", type="IMPORT", price=90)
        return found

    def order() -> ScoutProbeState:
        return ScoutProbeState(ship="P1", system="X1-TEST", markets=[f"X1-TEST-M{n}" for n in range(1, 5)],
                               refresh=timedelta(minutes=1), reread=timedelta(minutes=2), max_rounds=3)

    def cache(store):
        return SqlFetchCache(store.engine)

    store = StateStore.in_memory()
    sql = cache(store)
    await run_actor(server(), store, FetchWaypointsState(system="X1-TEST", max_age=None), cache=lambda _: sql)
    final, _ = await run_actor(server(), store, order(), cache=lambda _: sql)
    assert final.status is Status.DONE and final.rounds == 3 and final.reads < 12
    await assert_crash_safe(server, order, cache=cache)
