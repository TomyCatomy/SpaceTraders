"""The automation rules each phase wants: the idle-ship rules, built from the phase and what the controller sees."""
from actors.automation import Do, Join, Match, Rule, Start
from actors.dispatcher import DispatcherPolicy
from scripts.startup.buying import park_yards
from scripts.startup.choice import CONTRACT
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import SURVEYORS
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress

EXTRACTION_STARTED = "extraction_started"


def _rule(rule_id: str, kind: str, match: Match, params: dict | None = None) -> Rule:
    return Rule(id=rule_id, match=match, do=Do(start=Start(kind=kind, params=params or {})))


def scout_rule() -> Rule:
    """Probes that scout: one operation per system, so they split its markets (a join, else the first one starts)."""
    start = Start(kind="scout", pool=True)
    return Rule(id="startup-scout", match=Match(frames=["FRAME_PROBE"]),
                do=Do(join=Join(kind="scout", same_system=True), else_start=start))


def contract_rule(cfg: StartupConfig) -> Rule:
    """The command ship's contract rule. No params: the contract's goods are the budget's first claim, and the
    budget keeps `trade_reserve` (its `working_cash`, app.py) for the trade pool while the cash cannot pay for all
    of them; the pool's lean rounds (actors/trade/lean.py) compound it back."""
    return _rule("startup-contract", "contract", Match(roles=["COMMAND"]))


def desired_policy(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> DispatcherPolicy:
    """
    Rules, in the order the dispatcher tries them (`rules.py` turns the difference to the stored rules into
    AddRule / DeleteRule / OrderRules commands):
    1. `contract` for the command frigate (the income): always before TRADE, after it while the command ship's mode
       is contracts (`choice.py`); in trade mode it is left out, so the ship is not given a contract it would not
       choose (it trades in the pool).
    2. From PROBES: one `station` rule with `stay` per parked shipyard (`unique`: one probe each),
       then `scout` for other probes (they join the system's one scout operation).
    3. From FLEET until the extraction starts: `survey_sites` for the surveyor (the mining site is chosen from
       surveys; the job declines once every candidate has a valid survey). In EXTRACTION only while fewer than
       `min_surveys` are cached, so the tour can be ended and the surveyor join the operation.
    (The gate's buyers trade in a pool in EARN: phases/late.py, so that contracts can borrow them.)
    """
    rules = []
    if not phase.at_least(Phase.TRADE) or progress.command_mode == CONTRACT:
        rules.append(contract_rule(cfg))
    if phase.at_least(Phase.PROBES):
        rules += [_rule(f"startup-stay-{yard}", "station", Match(frames=["FRAME_PROBE"]),
                        {"waypoint": yard, "stay": True, "unique": True}) for yard in park_yards(obs, cfg)]
        rules.append(scout_rule())
    surveyors = obs.classes().get(SURVEYORS, [])
    short = phase is Phase.FLEET or obs.surveys < cfg.min_surveys
    if phase.at_least(Phase.FLEET) and EXTRACTION_STARTED not in progress.milestones and surveyors and short:
        rules.append(_rule("startup-survey", "survey_sites", Match(ships=surveyors[:1]),
                           {"one_way": cfg.extraction_drift}))
    return DispatcherPolicy(rules=rules, rescan_seconds=cfg.rescan_seconds)
