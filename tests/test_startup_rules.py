"""The startup controller's rules: the commands that turn the stored rules into the wanted ones, and what a resumed
run finds (rules stored by an older controller carry the ids `r1`, `r2`, ...)."""
from actors.automation import Rule
from actors.dispatcher import DispatcherPolicy
from runtime.control import AddRule, DeleteRule, OrderRules, SetAutomation, UpdateRule
from scripts.startup.rules import rule_commands


def policy(*rules: Rule, rescan: float = 600) -> DispatcherPolicy:
    return DispatcherPolicy(rules=list(rules), rescan_seconds=rescan)


def stored(*rules: Rule, rescan: float = 600) -> dict:
    return policy(*rules, rescan=rescan).model_dump(mode="json")


CONTRACT = dict(roles=["COMMAND"], params={"credit_floor": 40_000})
SCOUT = dict(frames=["FRAME_PROBE"])


def contract(rule_id: str = "") -> Rule:
    return Rule.starting("contract", id=rule_id, **CONTRACT)


def scout(rule_id: str = "") -> Rule:
    return Rule.starting("scout", id=rule_id, **SCOUT)


def commands(wanted: DispatcherPolicy, current: dict) -> list:
    return [c for _, _, c in rule_commands(wanted, current)]


def test_rules_that_are_already_stored_change_nothing_whatever_their_ids():
    older = stored(contract(), scout())  # ids r1, r2: made by the policy
    assert [r["id"] for r in older["rules"]] == ["r1", "r2"]
    assert commands(policy(contract("startup-contract"), scout("startup-scout")),
                    older) == []


def test_a_new_rule_is_added_at_its_place_and_one_nobody_wants_is_deleted():
    current = stored(contract(), scout())
    stay = Rule.starting("station", id="startup-stay-Y1", frames=["FRAME_PROBE"],
                         params={"waypoint": "Y1", "stay": True})
    found = commands(policy(contract("startup-contract"), stay, scout("x")), current)
    assert [type(c) for c in found] == [AddRule] and found[0].position == 1  # inserted: the order is already right
    assert found[0].rule["id"] == "startup-stay-Y1"
    swapped = commands(policy(scout("s"), contract("c")), current)
    assert swapped == [OrderRules(ids=["r2", "r1"])]
    gone = commands(policy(scout("startup-scout")), current)
    assert gone == [DeleteRule(rule_id="r1")]  # the order of what is left is already right


def test_a_rule_with_a_stored_id_and_other_content_is_updated_and_the_rescan_period_is_set():
    current = stored(Rule.starting("survey_sites", id="startup-survey", ships=["A-5"]))
    wanted = policy(Rule.starting("survey_sites", id="startup-survey", ships=["A-6"]), rescan=300)
    update, rescan = commands(wanted, current)
    assert isinstance(update, UpdateRule) and update.rule_id == "startup-survey"
    assert update.changes["match"]["ships"] == ["A-6"]
    assert rescan == SetAutomation(changes={"rescan_seconds": 300})
