import httpx
import pytest

from actors.contract import ContractState
from actors.supply import BuySupplierState, MineSupplierState
from actors.survey import SurveyState
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

MINER = "/my/ships/MINER-1"
ASTEROID = "X1-TEST-B9"


def world(units: int = 30) -> FakeServer:
    """
    A1 (start, sells fuel) -- S1 (30, 0) exports IRON_ORE -- D4 (60, 0) wants IRON_ORE -- B9 (40, 30), an asteroid
    whose deposits are IRON_ORE (twice as likely), COPPER_ORE and QUARTZ_SAND. MINER-1 (one mining laser, 40-unit
    hold) and the hauler SHIP-1 start at A1.
    """
    server = FakeServer()
    server.add_waypoint("X1-TEST-A1", 0, 0)
    server.add_waypoint("X1-TEST-S1", 30, 0)
    server.add_waypoint("X1-TEST-D4", 60, 0)
    server.add_asteroid(ASTEROID, 40, 30, deposits=["IRON_ORE", "IRON_ORE", "COPPER_ORE", "QUARTZ_SAND"])
    server.add_good("X1-TEST-S1", "IRON_ORE", "EXPORT", price=40, volume=15)
    server.add_good("X1-TEST-D4", "IRON_ORE", "IMPORT", price=90, volume=15)
    server.add_ship("SHIP-1", "X1-TEST-A1")
    server.add_ship("MINER-1", "X1-TEST-A1", mounts=["MOUNT_MINING_LASER_I"])
    server.contract("C1", ("IRON_ORE", "X1-TEST-D4", units), accepted=True)
    return server


def miner(units: int = 20, **kwargs) -> MineSupplierState:
    return MineSupplierState(ship="MINER-1", good="IRON_ORE", pickup=ASTEROID, units=units, **kwargs)


def sql_cache(store: StateStore) -> SqlFetchCache:
    return SqlFetchCache(store.engine)


async def test_miner_mines_its_good_and_jettisons_the_rest():
    server = world()
    start = server.clock.now()
    final, _ = await run_actor(server, StateStore.in_memory(), miner())
    assert final.status is Status.DONE, final.last_error
    assert final.held >= 20 and final.mined == final.held
    assert final.extractions == server.calls.count(f"POST {MINER}/extract") > 1  # none refused for a cooldown
    assert final.jettisoned > 0  # some yields were other ores
    snap = server.snapshot()
    assert snap["ships"]["MINER-1"][:2] == ("IN_ORBIT", ASTEROID)  # left at its pickup point, in orbit
    assert [g for g, _ in snap["cargo"]["MINER-1"] if g != "FUEL"] == ["IRON_ORE"]
    assert (server.clock.now() - start).total_seconds() >= (final.extractions - 1) * server.extract_cooldown


async def test_miner_keeps_other_cargo_it_started_with_and_can_keep_its_yields():
    server = world()
    server.ships["MINER-1"].cargo = {"FOOD": 3}
    final, _ = await run_actor(server, StateStore.in_memory(), miner(units=10, jettison=False))
    assert final.status is Status.DONE, final.last_error
    assert final.jettisoned == 0 and "POST /my/ships/MINER-1/jettison" not in server.calls
    held = dict(server.snapshot()["cargo"]["MINER-1"])
    assert held["FOOD"] == 3 and held["IRON_ORE"] == final.held > 0
    assert final.held >= 10 or sum(held.values()) == 40  # the target, or the other yields filled the hold


async def test_miner_needs_a_mining_laser():
    server = world()
    server.ships["MINER-1"].mounts = []
    final, _ = await run_actor(server, StateStore.in_memory(), miner())
    assert final.status is Status.FAILED and final.failed_permanently
    assert "has no mining laser" in final.last_error


async def survey_once(server: FakeServer, store: StateStore) -> None:
    """A surveyor at the asteroid makes one survey request; the surveys go to the cache."""
    server.add_ship("SURVEYOR-1", ASTEROID, mounts=["MOUNT_SURVEYOR_I"], status="IN_ORBIT")
    final, _ = await run_actor(server, store, SurveyState(ship="SURVEYOR-1", waypoint=ASTEROID, max_surveys=1),
                               cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    del server.ships["SURVEYOR-1"]


async def test_miner_extracts_with_the_best_cached_survey():
    server, store = world(), StateStore.in_memory()
    await survey_once(server, store)
    best = sql_cache(store).reader.best_survey(ASTEROID, "IRON_ORE", server.clock.now())
    server.calls.clear()
    final, _ = await run_actor(server, store, miner(units=10), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert f"POST {MINER}/extract/survey" in server.calls and f"POST {MINER}/extract" not in server.calls
    assert final.last_survey == best.signature


async def test_a_survey_the_server_rejects_is_dropped_and_mining_goes_on_without_it():
    server, store = world(), StateStore.in_memory()
    await survey_once(server, store)
    server.surveys.clear()  # the server no longer knows them: every one is invalid (4220)
    cache = sql_cache(store)
    now = server.clock.now()
    signatures = {v.signature for v in cache.reader.surveys(waypoint=ASTEROID, good="IRON_ORE", valid_at=now)}
    assert signatures
    server.calls.clear()
    final, _ = await run_actor(server, store, miner(units=10), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert server.calls.count(f"POST {MINER}/extract/survey") == len(signatures)  # each tried once, then dropped
    assert f"POST {MINER}/extract" in server.calls
    assert cache.reader.surveys(waypoint=ASTEROID, good="IRON_ORE", valid_at=now) == []


async def test_miner_is_crash_safe():
    report = await assert_crash_safe(world, lambda: miner(units=25))
    assert report.scenarios == 2 * report.reference_calls > 20


# --- a miner feeding the hauler ----------------------------------------------------------------------------------

def haul(*suppliers) -> ContractState:
    return ContractState(ship="SHIP-1", contract_id="C1", suppliers=list(suppliers or [miner()]))


async def test_hauler_collects_from_a_miner_in_orbit():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), haul())
    assert final.status is Status.DONE, final.last_error
    assert final.transferred == 30 and final.supply[0].received == 30
    assert server.calls.count(f"POST {MINER}/transfer") >= 1
    assert "POST /my/ships/MINER-1/dock" not in server.calls  # the hauler met it in orbit
    snap = server.snapshot()
    assert snap["contracts"]["C1"] == (True, True, [30])
    assert dict(snap["cargo"]["SHIP-1"]).get("IRON_ORE", 0) == 0


async def test_a_miner_and_a_hand_off_buyer_together():
    server = world(units=60)
    final, _ = await run_actor(server, StateStore.in_memory(),
                               haul(miner(), BuySupplierState(good="IRON_ORE", pickup="X1-TEST-S1")))
    assert final.status is Status.DONE, final.last_error
    assert server.snapshot()["contracts"]["C1"] == (True, True, [60])
    assert final.supply[0].received == 60 and final.handed_off == 0  # the miner covers it all; the buyer is spare


async def test_hauler_with_a_miner_is_crash_safe():
    report = await assert_crash_safe(world, haul)
    assert report.scenarios == 2 * report.reference_calls > 20


# --- the fake server's mining rules ------------------------------------------------------------------------------

async def test_fake_extract_and_jettison_rules():
    server = world()
    game = make_api(server.transport())

    async def refused(call) -> int:
        with pytest.raises(httpx.HTTPStatusError) as error:
            await call
        return error.value.response.json()["error"]["code"]

    assert await refused(game.fleet.extract("SHIP-1")) == 4243  # no laser
    assert await refused(game.fleet.extract("MINER-1")) == 4236  # docked
    server.ships["MINER-1"].status = "IN_ORBIT"
    assert await refused(game.fleet.extract("MINER-1")) == 4205  # A1 is no asteroid
    miner_ship = server.ships["MINER-1"]
    miner_ship.location = ASTEROID
    result = await game.fleet.extract("MINER-1")
    assert result.extraction.yield_.units == result.cargo.units > 0 and result.cooldown.remainingSeconds == 80
    assert await refused(game.fleet.extract("MINER-1")) == 4000  # cooling down
    good = result.extraction.yield_.symbol
    assert await refused(game.fleet.jettison("MINER-1", good, result.cargo.units + 1)) == 4219
    assert (await game.fleet.jettison("MINER-1", good, 1)).cargo.units == result.cargo.units - 1
