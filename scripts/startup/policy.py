"""The automation rules each phase wants: the idle-ship rules, built from the phase and what the controller sees."""
from actors.dispatcher import DispatcherPolicy, JobRule
from scripts.startup.buying import park_yards
from scripts.startup.choice import CONTRACT
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import SURVEYORS
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress

EXTRACTION_STARTED = "extraction_started"


def contract_rule(cfg: StartupConfig) -> JobRule:
    """The command ship's contract rule: its buyers keep `trade_reserve` (the trade pool's reserve, the cash the
    pool compounds from) unless a purchase completes the contract; the pool's lean rounds (lean.py) refill it."""
    return JobRule(id="startup-contract", job="contract", roles=["COMMAND"],
                   params={"credit_floor": cfg.trade_reserve})


def desired_policy(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> DispatcherPolicy:
    """
    Rules, in the order the dispatcher tries them (`rules.py` turns the difference to the stored rules into
    AddRule / DeleteRule / OrderRules commands):
    1. `contract` for the command frigate (the income): always before TRADE, after it while the command ship's mode
       is contracts (`choice.py`); in trade mode it is left out, so the ship is not given a contract it would not
       choose (it trades in the pool).
    2. From PROBES: one `stay` rule per parked shipyard (`unique`: one probe each), then `scout` for other probes.
    3. From FLEET until the extraction starts: `survey_sites` for the surveyor (the mining site is chosen from
       surveys; the job declines once every candidate has a valid survey). In EXTRACTION only while fewer than
       `min_surveys` are cached, so the tour can be ended and the surveyor join the operation.
    (The gate's buyers trade in a pool in EARN: phases/late.py, so that contracts can borrow them.)
    """
    rules = []
    if not phase.at_least(Phase.TRADE) or progress.command_mode == CONTRACT:
        rules.append(contract_rule(cfg))
    if phase.at_least(Phase.PROBES):
        rules += [JobRule(id=f"startup-stay-{yard}", job="stay", frames=["FRAME_PROBE"],
                          params={"waypoint": yard, "unique": True}) for yard in park_yards(obs, cfg)]
        rules.append(JobRule(id="startup-scout", job="scout", frames=["FRAME_PROBE"]))
    surveyors = obs.classes().get(SURVEYORS, [])
    short = phase is Phase.FLEET or obs.surveys < cfg.min_surveys
    if phase.at_least(Phase.FLEET) and EXTRACTION_STARTED not in progress.milestones and surveyors and short:
        rules.append(JobRule(id="startup-survey", job="survey_sites", ships=surveyors[:1]))
    return DispatcherPolicy(rules=rules, rescan_seconds=cfg.rescan_seconds)
