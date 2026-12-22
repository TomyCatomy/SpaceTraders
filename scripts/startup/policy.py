"""The automation rules each phase wants: the idle-ship rules, built from the phase and what the controller sees."""
from actors.automation import Do, Join, Match, Rule, Start
from actors.dispatcher import DispatcherPolicy
from scripts.startup.buying import park_yards, watch_markets
from scripts.startup.choice import CONTRACT
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import MINERS, SURVEYORS
from scripts.startup.observe import Observation
from scripts.startup.observe_survey import COMMAND_SURVEY_RULE
from scripts.startup.plan import wanted_goods
from scripts.startup.progress import Phase, Progress

EXTRACTION_STARTED = "extraction_started"
SURVEYS_DONE = "surveys_done"  # `min_surveys` valid surveys were seen in EXTRACTION (phases/__init__.py); never unset
MINING_STARTED = "mining_started"  # the extraction has its whole mining site
COMMAND_SURVEYED = "command_surveyed"  # the command ship's one survey tour has started; never again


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


def command_survey_wanted(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> bool:
    """From FLEET on, while no usable mining site is surveyed, the command ship (fast, big tank: the bought surveyor
    drifts to its first asteroid) makes one tour of the `command_surveys` best candidates, once."""
    return (cfg.command_surveys > 0 and phase.at_least(Phase.FLEET) and phase is not Phase.DONE
            and obs.command_targets and not obs.command_surveyed
            and not {SURVEYS_DONE, COMMAND_SURVEYED} & progress.milestones.keys())


def _toward(obs: Observation, cfg: StartupConfig) -> dict:
    """Surveys go where the miners can get to soon."""
    miners = obs.classes().get(MINERS, [])
    return {"near": miners[0], "within": cfg.site_flight_max} if miners else {}


def _command_survey_rule(obs: Observation, progress: Progress, cfg: StartupConfig) -> Rule:
    params = {"drift": cfg.extraction_drift, "limit": cfg.command_surveys, "empty_hold": True, **_toward(obs, cfg)}
    if progress.plan:
        params["goods"] = wanted_goods(progress.plan, obs.chain)
    return _rule(COMMAND_SURVEY_RULE, "survey_sites", Match(ships=[obs.command_ship()]), params)


def desired_policy(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> DispatcherPolicy:
    """
    Rules, in the order the dispatcher tries them (`rules.py` turns the difference to the stored rules into
    AddRule / DeleteRule / OrderRules commands):
    0. While `command_survey_wanted`: the command frigate's `survey_sites` tour, ahead of its contract rule, so it
       gets it when it is next idle (a running contract ends first).
    1. `contract` for the command frigate (the income): always before TRADE, after it while the command ship's mode
       is contracts (`choice.py`); in trade mode it is left out, so the ship is not given a contract it would not
       choose (it trades in the pool).
    2. From PROBES: one `station` rule with `stay` per parked shipyard (`unique`: one probe each), likewise one per
       gate maker's market from PLAN on (`watch_markets`), then `scout` for other probes (they join the one scout
       operation of the system).
    3. From FLEET on: `survey_sites` for the surveyors (`survey_rules`; the mining site is chosen from surveys;
       the job declines once every candidate has a valid survey, and skips targets the dispatcher recorded as
       refused). Wanted by milestones only, never by the live survey count, so it does not flap across ticks and
       restarts.
    (The gate's buyers trade in a pool in EARN: phases/late.py, so that contracts can borrow them.)
    """
    rules = []
    if command_survey_wanted(phase, obs, progress, cfg):
        rules.append(_command_survey_rule(obs, progress, cfg))
    if not phase.at_least(Phase.TRADE) or progress.command_mode == CONTRACT:
        rules.append(contract_rule(cfg))
    if phase.at_least(Phase.PROBES):
        rules += [_rule(f"startup-stay-{yard}", "station", Match(frames=["FRAME_PROBE"]),
                        {"waypoint": yard, "stay": True, "unique": True}) for yard in park_yards(obs, cfg)]
        rules += [_rule(f"startup-watch-{market}", "station", Match(frames=["FRAME_PROBE"]),
                        {"waypoint": market, "stay": True, "unique": True}) for market in watch_markets(obs, cfg)]
        rules.append(scout_rule())
    if phase.at_least(Phase.FLEET):
        rules += survey_rules(obs, progress, cfg)
    return DispatcherPolicy(rules=rules, rescan_seconds=cfg.rescan_seconds)


def survey_rules(obs: Observation, progress: Progress, cfg: StartupConfig) -> list[Rule]:
    """One `survey_sites` rule per surveyor, each touring its own share of the candidates. The first surveyor's
    ends with `surveys_done` (it joins the mining site), the others' once mining has started."""
    surveyors = obs.classes().get(SURVEYORS, [])[:cfg.surveyors]
    rules = []
    for index, ship in enumerate(surveyors):
        if (SURVEYS_DONE if index == 0 else MINING_STARTED) in progress.milestones:
            continue
        params = {"drift": cfg.extraction_drift, **_toward(obs, cfg)}
        if len(surveyors) > 1:
            params["share"] = [index, len(surveyors)]
        rule_id = "startup-survey" if index == 0 else f"startup-survey-{index + 1}"
        rules.append(_rule(rule_id, "survey_sites", Match(ships=[ship]), params))
    return rules
