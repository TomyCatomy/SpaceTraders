"""Refresh tiers: a probe reads the markets due against their own target, the most overdue first when behind, and
sleeps while none is; a system needs fewer probes for markets read less often."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from support.scout import world

from actors.fetch import FetchWaypointsState
from actors.scout import ScoutProbeState, probe_need
from actors.scout.lean import round_spacing, skipped_markets
from actors.scout.rotation import due_now
from actors.scout.tiers import Tiers
from harness.crash import assert_crash_safe, run_actor
from models.systems.market import Market
from models.systems.waypoint import Waypoint
from runtime.cache import SqlFetchCache
from runtime.cache.views import Cached, MarketView
from runtime.state import Status
from runtime.store import StateStore

NOW = datetime(2030, 1, 1, tzinfo=timezone.utc)
S = "X1-S"
EVERY = timedelta(minutes=50)
FAST, MIDDLE, SLOW = 3000.0, 7200.0, 14400.0
NAMES = [f"M{i}" for i in range(6)]


class Reader:
    """Six markets in a row, each with its own price age (None: never read)."""

    def __init__(self, **minutes):
        self.ages = {m: timedelta(minutes=minutes.get(m, 50)) if minutes.get(m, 50) is not None else None
                     for m in NAMES}

    def market(self, name: str) -> MarketView:
        age = self.ages[name]
        iron = [{"symbol": "IRON", "name": "IRON", "description": "IRON"}]
        market = Market(symbol=name, exchange=iron, exports=[], imports=[], tradeGoods=None)
        return MarketView(market, NOW, None if age is None else NOW - age)

    def waypoints(self, system: str) -> Cached:
        return Cached([Waypoint(symbol=name, type="PLANET", systemSymbol=S, x=100 * i, y=0, orbitals=[],
                                traits=[{"symbol": "MARKETPLACE", "name": "m", "description": "m"}])
                       for i, name in enumerate(NAMES)], NOW)


def probe(reread: float = 60) -> ScoutProbeState:
    return ScoutProbeState(ship="P", system=S, markets=list(NAMES), reread=timedelta(minutes=reread), refresh=EVERY)


@pytest.mark.parametrize("target,age,due", [
    (FAST, 1, True), (MIDDLE, 50, False), (MIDDLE, 99, True), (SLOW, 150, False), (SLOW, 185, True)])
def test_a_market_is_due_when_it_would_miss_its_target(target, age, due):
    assert Tiers(target, {}).due("M", timedelta(minutes=age), EVERY) is due


def test_a_market_weighs_the_share_of_rounds_that_read_it():
    tiers = Tiers(SLOW, {"F": FAST, "M": MIDDLE})
    assert [tiers.weight(m, EVERY) for m in ("F", "M", "S")] == [1, 0.5, 0.25]


def test_only_due_markets_and_never_read_ones_are_read_even_with_time_to_spare():
    reader = Reader(M0=10, M1=10, M2=110, M3=190, M4=None)
    tiers = Tiers(SLOW, {"M0": FAST, "M1": MIDDLE, "M2": MIDDLE})
    assert skipped_markets(probe(600), reader, NOW, tiers) == ["M1", "M5"]  # M5 is slow and 50 min old
    assert skipped_markets(probe(600), reader, NOW) == []  # tiers off: as before


def test_behind_the_most_overdue_against_its_target_goes_first():
    reader = Reader(M0=90, M1=190, M2=100, M3=10, M4=10, M5=10)
    tiers = Tiers(SLOW, {"M0": FAST, "M2": MIDDLE})
    # due: M0 (1.8 of its target), M1 (0.8), M2 (0.83); three minutes hold one of them, the most overdue
    skipped = skipped_markets(probe(3), reader, NOW, tiers)
    assert "M0" not in skipped and "M1" in skipped and "M2" in skipped


def test_rounds_stay_apart_by_the_refresh_interval_with_tiers():
    state = probe()
    state.skipped = NAMES[1:]
    assert round_spacing(state, Reader(), Tiers(SLOW, {})) == EVERY


def test_slower_markets_need_fewer_probes():
    reader = Reader()
    every = 400.0  # seconds: the six markets 100 apart need several probes to all be read this often
    fast = probe_need(reader, S, every, Tiers(every, {}))
    assert probe_need(reader, S, every) == fast
    assert probe_need(reader, S, every, Tiers(every * 4.8, {})) < fast


async def test_a_probe_sleeps_while_nothing_is_due_and_is_crash_safe(monkeypatch):
    tiers = Tiers(3600.0, {"X1-TEST-M1": 60.0})  # M1 always due, the others only every hour
    for module in ("actors.scout.rotation", "actors.scout.here"):
        monkeypatch.setattr(f"{module}.tiers_of", lambda supervisor: tiers)

    def order() -> ScoutProbeState:
        return ScoutProbeState(ship="P1", system="X1-TEST", markets=[f"X1-TEST-M{n}" for n in range(1, 4)],
                               refresh=timedelta(minutes=5), reread=timedelta(minutes=10), max_rounds=4)

    def only_far() -> ScoutProbeState:  # nothing due once read: rounds are slept through, not spun
        state = order()
        state.markets = ["X1-TEST-M2", "X1-TEST-M3"]
        return state

    def cache(store):
        return SqlFetchCache(store.engine)

    for make, hours in ((order, 0), (only_far, 2)):
        store = StateStore.in_memory()
        sql = cache(store)
        server = world()
        await run_actor(server, store, FetchWaypointsState(system="X1-TEST", max_age=None), cache=lambda _: sql)
        began = server.clock.now()
        final, _ = await run_actor(server, store, make(), cache=lambda _: sql)
        assert final.status is Status.DONE and final.rounds == 4 and final.reads <= 9
        assert server.clock.now() - began >= timedelta(hours=hours)
    await assert_crash_safe(world, order, cache=cache)


def test_a_probe_with_nothing_due_keeps_a_market_an_older_hq_could_fly_to(monkeypatch):
    monkeypatch.setattr("actors.scout.rotation.tiers_of", lambda supervisor: Tiers(SLOW, {}))
    reader = Reader(**dict.fromkeys(NAMES, 1))
    ctx = SimpleNamespace(cache=SimpleNamespace(reader=reader), supervisor=None, clock=SimpleNamespace(now=lambda: NOW))
    state = probe()
    state.skipped = list(NAMES)  # its round left every market for later
    assert not due_now(state, ctx)
    assert state.current in state.markets and state.current in state.skipped and state.busy_until == NOW + EVERY
    reader.ages["M3"] = timedelta(hours=5)
    assert due_now(state, ctx) and state.current == "M3"
