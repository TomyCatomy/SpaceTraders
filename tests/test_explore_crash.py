"""Explore survives a crash anywhere: no probe is bought twice, no system claimed twice, the same end state."""
from support.explore import A, H, sql_cache, world

from actors.explore import ExploreState
from harness.crash import assert_crash_safe


def small():
    return world({H: [A], A: [H]})


def make_state() -> ExploreState:
    return ExploreState(probes=["P1"], handover=False, keep_scouting=False)


async def test_exploring_is_crash_safe():
    report = await assert_crash_safe(small, make_state, cache=sql_cache)
    assert report.reference_calls > 20
