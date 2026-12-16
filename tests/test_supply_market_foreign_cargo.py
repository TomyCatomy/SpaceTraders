"""A ship that comes to a supply_market full of other goods (out of a trade pool) sells them before it buys."""
import pytest
from support.supply_market import D4, plan, run, sql_cache, world

from harness.crash import assert_crash_safe
from runtime.state import Status


def full_hold_world():
    server = world()
    server.add_good(D4, "COPPER_ORE", "IMPORT", price=90, volume=40, sell=30)
    server.ships["SHIP-1"].cargo = {"COPPER_ORE": 40}  # the trade pool's last lot, a full hold
    return server


async def test_foreign_cargo_is_sold_first_not_stranded_or_jettisoned():
    server = full_hold_world()
    final, _ = await run(server, plan(units=30))
    assert final.status is Status.DONE, final.last_error
    assert final.sold == 30 and final.reason is None
    assert server.snapshot()["cargo"]["SHIP-1"] == []
    calls = " ".join(server.calls)
    assert "/sell" in calls and "/jettison" not in calls


@pytest.mark.slow
async def test_supply_with_a_full_foreign_hold_is_crash_safe():
    report = await assert_crash_safe(full_hold_world, lambda: plan(units=30), cache=sql_cache)
    assert report.scenarios == report.expected_scenarios
