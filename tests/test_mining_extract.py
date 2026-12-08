"""Extracting: the client and fake server rules, and MineGood."""
from datetime import timedelta

import httpx
import pytest
from support.mining import A1, AST, LASER, mine, sql_cache, world

from actors.mining import MineGood, MiningError, can_mine
from client.errors import PERMANENT_ERROR_CODES, TRANSFER_TARGET_CODES, error_code
from harness.crash import assert_crash_safe, make_api, run_actor
from harness.fake_server import FakeServer
from models.fleet.survey import Survey
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore


def survey(server: FakeServer, signature: str, deposits: list[str], size: str = "SMALL", minutes: int = 60 * 24 * 7,
           handed_out: bool = True) -> Survey:
    """A survey of AST as the server would hand it out (`handed_out=False`: one the server never made)."""
    expiration = (server.clock.now() + timedelta(minutes=minutes)).isoformat(timespec="milliseconds")
    raw = {"signature": signature, "symbol": AST, "deposits": [{"symbol": d} for d in deposits], "size": size,
           "expiration": expiration.replace("+00:00", "Z")}
    if handed_out:
        server.surveys[signature] = raw
    return Survey.model_validate(raw)


async def test_client_extracts_transfers_and_jettisons_under_the_api_rules():
    server = world()
    server.ships["H1"].location, server.ships["H1"].status = AST, "IN_ORBIT"
    client = make_api(server.transport())
    result = await client.fleet.extract("M1")
    assert (result.extraction.shipSymbol, result.extraction.yield_.symbol, result.extraction.yield_.units) == (
        "M1", "IRON_ORE", 4)
    assert result.cooldown.remainingSeconds == 60 and result.cargo.units == 4
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.extract("M1")
    assert error_code(caught.value) == 4000  # cooldown

    moved = await client.fleet.transfer("M1", "IRON_ORE", 3, "H1")
    assert moved.cargo.units == 1 and moved.targetCargo.units == 3
    server.ships["H1"].status = "DOCKED"
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.transfer("M1", "IRON_ORE", 1, "H1")
    assert error_code(caught.value) == 4271  # one docked, one in orbit
    server.ships["H1"].status, server.ships["H1"].location = "IN_ORBIT", A1
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.transfer("M1", "IRON_ORE", 1, "H1")
    assert error_code(caught.value) == 4234  # not at the same waypoint
    server.ships["H1"].location, server.ships["H1"].cargo = AST, {"IRON_ORE": 16}
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.transfer("M1", "IRON_ORE", 1, "H1")
    assert error_code(caught.value) == 4217  # no room
    assert {4217, 4234, 4271} == TRANSFER_TARGET_CODES and not TRANSFER_TARGET_CODES & PERMANENT_ERROR_CODES

    dumped = await client.fleet.jettison("M1", "IRON_ORE", 1)
    assert dumped.cargo.units == 0
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.jettison("M1", "IRON_ORE", 1)
    assert error_code(caught.value) == 4218


async def test_fake_server_extraction_with_surveys_and_a_full_hold():
    server = world(miners=("M1",))
    client = make_api(server.transport())
    good = survey(server, "S-GOOD", ["IRON_ORE", "COPPER_ORE"], size="SMALL")
    forged = survey(server, "S-FORGED", ["IRON_ORE"], handed_out=False)
    old = survey(server, "S-OLD", ["IRON_ORE"], minutes=-1)
    codes = []
    for s in (forged, old):
        with pytest.raises(httpx.HTTPStatusError) as caught:
            await client.fleet.extract_with_survey("M1", s)
        codes.append(error_code(caught.value))
    assert codes == [4220, 4221]
    yields = []
    for _ in range(2):  # 8-unit hold: two extractions of 4
        server.clock.advance(60)
        yields.append((await client.fleet.extract_with_survey("M1", good)).extraction.yield_.symbol)
    assert yields == ["IRON_ORE", "COPPER_ORE"]  # the survey's deposits in turn
    server.clock.advance(60)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.extract("M1")
    assert error_code(caught.value) == 4228  # hold full
    server.ships["M1"].cargo = {}
    await client.fleet.extract_with_survey("M1", good)  # SMALL: three uses
    server.clock.advance(60)
    with pytest.raises(httpx.HTTPStatusError) as caught:
        await client.fleet.extract_with_survey("M1", good)
    assert error_code(caught.value) == 4224  # exhausted


def test_can_mine_and_error_codes():
    assert can_mine(["MOUNT_MINING_LASER_II"]) and not can_mine(["MOUNT_SURVEYOR_I"])
    assert {4231, 4232, 4233, 4261} <= PERMANENT_ERROR_CODES
    assert not {4000, 4217, 4218, 4219, 4228, 4234, 4253, 4271} & PERMANENT_ERROR_CODES


async def test_mine_good_extracts_until_it_gained_units_and_jettisons_the_rest():
    server = world(miners=("M1",))
    server.ships["M1"].cargo = {"COPPER_ORE": 2}  # carried before: never jettisoned
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=5))
    assert final.status is Status.DONE, final.last_error
    assert final.gained >= 5 and final.held == server.ships["M1"].cargo["IRON_ORE"]
    assert server.ships["M1"].cargo.get("COPPER_ORE") == 2 and "QUARTZ_SAND" not in server.ships["M1"].cargo
    assert (final.location, final.nav_status) == (AST, "IN_ORBIT")


async def test_mine_good_stops_with_a_full_hold():
    server = world(miners=("M1",), deposits=("IRON_ORE",))
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=50))
    assert final.status is Status.DONE and final.gained == 8 and final.held == 8  # an 8-unit hold


async def test_mine_good_travels_to_the_asteroid_and_needs_a_laser():
    server = world(miners=("M1",))
    server.ships["M1"].location, server.ships["M1"].status = A1, "DOCKED"
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=4))
    assert final.status is Status.DONE, final.last_error
    assert server.ships["M1"].location == AST and final.gained >= 4
    final, _ = await run_actor(world(miners=("M1",), miner_mounts=()), StateStore.in_memory(), mine())
    assert final.status is Status.FAILED and "no mining laser" in final.last_error
    assert MineGood.is_permanent(MiningError("x"))


async def test_mine_good_extracts_with_the_best_survey_and_drops_unusable_ones():
    server = world(miners=("M1",), deposits=("QUARTZ_SAND",))  # without a survey it only finds quartz
    store = StateStore.in_memory()
    cache = SqlFetchCache(store.engine)
    cache.store_surveys([survey(server, "S-FORGED", ["IRON_ORE"], size="LARGE", handed_out=False),  # best, but 4220
                         survey(server, "S-SMALL", ["IRON_ORE", "IRON_ORE", "QUARTZ_SAND"], size="SMALL"),
                         survey(server, "S-WORSE", ["IRON_ORE", "QUARTZ_SAND"], size="LARGE")], server.clock.now())
    server.ships["M1"].cargo_capacity = 40
    final, _ = await run_actor(server, store, mine(units=16), cache=lambda _: cache)
    assert final.status is Status.DONE, final.last_error
    used = [s for _, _, _, s in server.extractions]
    assert used[:3] == ["S-SMALL"] * 3 and set(used[3:]) == {"S-WORSE"}  # the best valid share first, until exhausted
    assert final.surveys_dropped == 2  # the forged one (4220) and the exhausted one (4224)


async def test_a_miner_with_a_surveyor_surveys_when_no_survey_has_the_good():
    server = world(miners=("M1",), miner_mounts=(LASER, "MOUNT_SURVEYOR_I"))
    final, _ = await run_actor(server, StateStore.in_memory(), mine(units=8), cache=sql_cache)
    assert final.status is Status.DONE, final.last_error
    assert final.surveys_made >= 1 and server.calls.index("POST /my/ships/M1/survey") < server.calls.index(
        "POST /my/ships/M1/extract/survey")
    assert not any(" 409" in c for c in server.calls)


@pytest.mark.parametrize("cache", [None, sql_cache], ids=["no-cache", "sql-cache"])
async def test_mine_good_is_crash_safe(cache):
    report = await assert_crash_safe(lambda: world(miners=("M1",)), lambda: mine(units=8), cache=cache)
    assert report.scenarios == 2 * report.reference_calls
