"""The `startup-survey` rule follows milestones only (no flapping across ticks and resumes);
refused targets are not awaited."""
from support.startup import config
from support.startup_obs import NOW, observation, progress

from scripts.startup.phases import decide
from scripts.startup.policy import EXTRACTION_STARTED, SURVEYS_DONE, desired_policy
from scripts.startup.progress import Phase
from scripts.startup.rules import rule_commands
from scripts.startup.sites import SiteView

CFG = config(min_surveys=2)


def ids(phase, obs, prog) -> list[str]:
    return [r.id for r in desired_policy(phase, obs, prog, CFG).rules]


def marks(obs, prog) -> list:
    return [a for a in decide(Phase.EXTRACTION, obs, prog, CFG) if a.milestone == SURVEYS_DONE]


def test_the_rule_does_not_flap_while_the_survey_count_changes():
    prog = progress(Phase.FLEET)
    seen = {tuple(ids(Phase.FLEET, observation("FPV", surveys=n), prog)) for n in (0, 1, 2, 5, 0)}
    assert len(seen) == 1 and "startup-survey" in next(iter(seen))
    prog = progress(Phase.EXTRACTION)
    seen = {tuple(ids(Phase.EXTRACTION, observation("FPV", surveys=n), prog)) for n in (0, 2, 1, 0)}
    assert len(seen) == 1 and "startup-survey" in next(iter(seen))


def test_the_milestone_is_recorded_once_and_ends_the_rule_for_good():
    prog = progress(Phase.EXTRACTION)
    assert not marks(observation("FPV", surveys=1), prog)
    assert len(marks(observation("FPV", surveys=2), prog)) == 1
    prog.reach(SURVEYS_DONE, NOW)  # what the controller does
    assert not marks(observation("FPV", surveys=2), prog)
    for surveys in (0, 2):  # the cache empties and refills: the rule stays gone
        assert "startup-survey" not in ids(Phase.EXTRACTION, observation("FPV", surveys=surveys), prog)


def test_a_resumed_run_keeps_the_stored_rule_and_two_ticks_give_no_commands():
    prog = progress(Phase.EXTRACTION)
    first = desired_policy(Phase.EXTRACTION, observation("FPV", surveys=0), prog, CFG)
    stored = first.model_dump(mode="json")
    for surveys in (0, 1, 3):
        again = desired_policy(Phase.EXTRACTION, observation("FPV", surveys=surveys), prog, CFG)
        assert rule_commands(again, stored) == []
    prog.reach(EXTRACTION_STARTED, NOW)
    assert "startup-survey" not in ids(Phase.EXTRACTION, observation("FPV"), prog)


def test_a_site_whose_survey_was_refused_for_good_is_not_waited_for():
    from scripts.startup.phases.extraction import _waiting_for_surveys
    sites = {"MINE": SiteView(reachable=["X1-TEST-AS1"], known=["X1-TEST-AS1"])}
    prog = progress(Phase.EXTRACTION)
    assert _waiting_for_surveys(observation("FPV", sites=sites), prog, True)
    refused = observation("FPV", sites=sites, refused_surveys=["X1-TEST-AS1"])
    assert not _waiting_for_surveys(refused, prog, True)
