"""ExtractCargo: mine or siphon until one more yield could overflow the hold; jettison what no market buys."""
import pytest
from support.extraction import AST, GAS, T0, seeded_cache, world

from actors.extract import (
    MINE,
    SIPHON,
    ExtractCargoState,
    best_by_value,
    survey_value,
    weighted_value,
    yield_guess,
)
from harness.crash import assert_crash_safe, run_actor
from runtime.cache import SqlFetchCache
from runtime.state import Status
from runtime.store import StateStore

VALUES = {"IRON_ORE": 50.0, "COPPER_ORE": 120.0}


def order(**kwargs) -> ExtractCargoState:
    return ExtractCargoState(ship="M1", at=AST, values=VALUES, **kwargs)


async def test_it_mines_until_one_more_yield_could_overflow_and_jettisons_what_nobody_buys():
    server = world()
    server.ships["M1"].cargo_capacity = 16  # yields in turn: IRON_ORE, IRON_ORE, COPPER_ORE, ICE_WATER, IRON_ORE
    final, _ = await run_actor(server, StateStore.in_memory(), order(min_room=4))
    assert final.status is Status.DONE, final.last_error
    assert server.ships["M1"].cargo == {"IRON_ORE": 12, "COPPER_ORE": 4}  # full: one more yield would overflow
    assert final.max_yield == 4 and final.extractions == 5 and final.jettisoned == {"ICE_WATER": 4}


async def test_goods_worth_less_than_the_minimum_are_jettisoned_right_after_the_extraction():
    server = world()
    server.ships["M1"].cargo_capacity = 16
    final, _ = await run_actor(server, StateStore.in_memory(), order(min_room=4, min_value=60.0))
    assert final.status is Status.DONE, final.last_error
    copper = server.ships["M1"].cargo["COPPER_ORE"]
    assert server.ships["M1"].cargo == {"COPPER_ORE": copper} and copper > 12  # IRON_ORE (50) is below 60 now
    assert final.jettisoned["IRON_ORE"] > 0 and final.kept_units() == copper and final.first_extract_at is not None
    assert order(min_value=60.0).kept_values() == {"IRON_ORE": 0.0, "COPPER_ORE": 120.0}


async def test_without_values_it_keeps_everything_and_stops_at_its_guessed_yield():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(), ExtractCargoState(ship="M1", at=AST))
    assert final.status is Status.DONE, final.last_error
    assert final.guess == 7 and final.extractions == 1 and final.jettisoned == {}  # room 4 < 7 after one yield


async def test_a_siphon_drone_siphons_the_gas_giant():
    server = world()
    final, _ = await run_actor(server, StateStore.in_memory(),
                               ExtractCargoState(ship="D1", at=GAS, mode=SIPHON, min_room=4))
    assert final.status is Status.DONE, final.last_error
    assert server.ships["D1"].cargo == {"HYDROCARBON": 4, "LIQUID_HYDROGEN": 4}
    assert sum("/siphon" in c for c in server.calls) == 2 and not any("/extract" in c for c in server.calls)


async def test_a_ship_without_the_mount_fails_at_once():
    final, _ = await run_actor(world(), StateStore.in_memory(), ExtractCargoState(ship="D1", at=GAS, mode=MINE))
    assert final.status is Status.FAILED and "no mount to mine" in final.last_error


async def test_it_extracts_with_the_survey_worth_most_and_drops_exhausted_ones():
    server = world()
    store = StateStore.in_memory()
    cache = seeded_cache(store)
    copper = _survey(server, cache, ["COPPER_ORE", "COPPER_ORE", "IRON_ORE"], "SMALL")
    _survey(server, cache, ["IRON_ORE", "ICE_WATER", "ICE_WATER"], "LARGE")
    server.ships["M1"].cargo_capacity = 16  # 4 extractions; the SMALL copper survey lasts 3
    final, _ = await run_actor(server, store, order(min_room=1), cache=lambda s: SqlFetchCache(s.engine))
    assert final.status is Status.DONE, final.last_error
    used = [sig for _, _, _, sig in server.extractions]
    assert used[:3] == [copper] * 3 and final.surveys_dropped == 1 and cache.reader.survey(copper) is None


def _survey(server, cache, deposits: list[str], size: str) -> str:
    from models.fleet.survey import Survey
    signature = f"S-{size}"
    raw = {"signature": signature, "symbol": AST, "deposits": [{"symbol": d} for d in deposits],
           "expiration": (T0.replace(year=T0.year + 1)).isoformat(), "size": size}
    server.surveys[signature] = raw
    cache.store_surveys([Survey.model_validate(raw)], T0)
    return signature


@pytest.mark.parametrize("cache", [None, seeded_cache], ids=["no-cache", "sql-cache"])
async def test_extracting_is_crash_safe(cache):
    report = await assert_crash_safe(world, lambda: order(min_room=4), cache=cache)
    assert report.scenarios == 2 * report.reference_calls


def test_values_of_surveys():
    class View:
        def __init__(self, deposits, size, signature="X"):
            self.deposits, self.size, self.signature, self.expiration = deposits, size, signature, T0
    rich, poor = View(["COPPER_ORE", "IRON_ORE"], "SMALL", "A"), View(["ICE_WATER", "IRON_ORE"], "LARGE", "B")
    assert survey_value(rich.deposits, VALUES) == 85.0 and survey_value([], VALUES) == 0.0
    assert best_by_value([poor, rich], VALUES) is rich and best_by_value([View(["ICE_WATER"], "LARGE")], VALUES) is None
    assert weighted_value([rich, poor], VALUES) == pytest.approx((85 + 25 * 3) / 4)
    assert yield_guess(["MOUNT_MINING_LASER_II", "MOUNT_SURVEYOR_I"], MINE) == 10
    assert yield_guess(["MOUNT_GAS_SIPHON_I", "MOUNT_GAS_SIPHON_I"], SIPHON) == 14
