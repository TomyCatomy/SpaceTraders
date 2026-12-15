"""The startup controller's rules: the commands that turn the stored rules into the wanted ones, and what a resumed
run finds (rules stored by an older controller carry the ids `r1`, `r2`, ...)."""
from actors.dispatcher import DispatcherPolicy, JobRule
from runtime.control import AddRule, DeleteRule, OrderRules, SetAutomation, UpdateRule
from scripts.startup.rules import rule_commands


def policy(*rules: JobRule, rescan: float = 600) -> DispatcherPolicy:
    return DispatcherPolicy(rules=list(rules), rescan_seconds=rescan)


def stored(*rules: JobRule, rescan: float = 600) -> dict:
    return policy(*rules, rescan=rescan).model_dump(mode="json")


CONTRACT = dict(job="contract", roles=["COMMAND"], params={"credit_floor": 40_000})
SCOUT = dict(job="scout", frames=["FRAME_PROBE"])


def commands(wanted: DispatcherPolicy, current: dict) -> list:
    return [c for _, _, c in rule_commands(wanted, current)]


def test_rules_that_are_already_stored_change_nothing_whatever_their_ids():
    older = stored(JobRule(**CONTRACT), JobRule(**SCOUT))  # ids r1, r2: made by the policy
    assert [r["id"] for r in older["rules"]] == ["r1", "r2"]
    assert commands(policy(JobRule(id="startup-contract", **CONTRACT), JobRule(id="startup-scout", **SCOUT)),
                    older) == []


def test_a_new_rule_is_added_at_its_place_and_one_nobody_wants_is_deleted():
    current = stored(JobRule(**CONTRACT), JobRule(**SCOUT))
    stay = JobRule(id="startup-stay-Y1", job="stay", frames=["FRAME_PROBE"], params={"waypoint": "Y1"})
    found = commands(policy(JobRule(id="startup-contract", **CONTRACT), stay, JobRule(id="x", **SCOUT)), current)
    assert [type(c) for c in found] == [AddRule] and found[0].position == 1  # inserted: the order is already right
    assert found[0].rule["id"] == "startup-stay-Y1"
    swapped = commands(policy(JobRule(id="s", **SCOUT), JobRule(id="c", **CONTRACT)), current)
    assert swapped == [OrderRules(ids=["r2", "r1"])]
    gone = commands(policy(JobRule(id="startup-scout", **SCOUT)), current)
    assert gone == [DeleteRule(rule_id="r1")]  # the order of what is left is already right


def test_a_rule_with_a_stored_id_and_other_content_is_updated_and_the_rescan_period_is_set():
    current = stored(JobRule(id="startup-survey", job="survey_sites", ships=["A-5"]))
    wanted = policy(JobRule(id="startup-survey", job="survey_sites", ships=["A-6"]), rescan=300)
    update, rescan = commands(wanted, current)
    assert isinstance(update, UpdateRule) and update.rule_id == "startup-survey"
    assert update.changes["match"]["ships"] == ["A-6"]
    assert rescan == SetAutomation(changes={"rescan_seconds": 300})
