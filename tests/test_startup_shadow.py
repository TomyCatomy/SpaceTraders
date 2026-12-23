from support.startup import config
from support.startup_obs import observation, progress

from scripts.startup.planner import Forecast, LeaderRule, Plan, Settings
from scripts.startup.progress import Phase
from scripts.startup.shadow import describe, shadow


async def test_a_failing_part_is_passed_over_and_logs_nothing():
    class Broken:
        def __getattr__(self, name):
            raise RuntimeError(name)

    run = progress(Phase.GATE)
    assert await shadow(observation("FPHH"), run, Broken(), config(), lambda: [], Broken()) == []


def test_the_planner_line_names_both_forecasts():
    pick = Settings({"FAB_MATS": 4.0}, 4, 2, 0)
    rule = Settings(LeaderRule(3.0, 1.75), 4, 0, 1)
    late = Forecast(None, 50, 0, note="not complete within the horizon")
    text = describe(Plan(pick, Forecast(17.5, 100, 0), rule, late))
    assert text.startswith("would pick ceilings {'FAB_MATS': 4.0}") and "17.5 h" in text
    assert "current rule ceilings 3.0/1.75" in text and "no estimate (not complete within the horizon)" in text
