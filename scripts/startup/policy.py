"""The dispatcher policy each phase wants: the idle-ship rules, built from the phase and what the controller sees."""
from actors.dispatcher import DispatcherPolicy, JobRule
from scripts.startup.buying import park_yards
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import HAULERS, SURVEYORS
from scripts.startup.observe import Observation
from scripts.startup.progress import Phase, Progress

EXTRACTION_STARTED = "extraction_started"


def desired_policy(phase: Phase, obs: Observation, progress: Progress, cfg: StartupConfig) -> DispatcherPolicy:
    """
    Rules, in the order the dispatcher tries them:
    1. `contract` for the command frigate, from the start to the end (the income).
    2. From PROBES: one `stay` rule per parked shipyard (`unique`: one probe each), then `scout` for other probes.
    3. From FLEET until the extraction starts: `survey_sites` for the surveyor (the mining site is chosen from
       surveys; the job declines once every candidate has a valid survey). In EXTRACTION only while fewer than
       `min_surveys` are cached, so the tour can be ended and the surveyor join the operation.
    4. In EARN (with `earn_trade`): `trade` for the haulers the extraction does not hold (the gate's buyers).
    """
    rules = [JobRule(job="contract", roles=["COMMAND"])]
    if phase.at_least(Phase.PROBES):
        rules += [JobRule(job="stay", frames=["FRAME_PROBE"], params={"waypoint": yard, "unique": True})
                  for yard in park_yards(obs, cfg)]
        rules.append(JobRule(job="scout", frames=["FRAME_PROBE"]))
    surveyors = obs.classes().get(SURVEYORS, [])
    short = phase is Phase.FLEET or obs.surveys < cfg.min_surveys
    if phase.at_least(Phase.FLEET) and EXTRACTION_STARTED not in progress.milestones and surveyors and short:
        rules.append(JobRule(job="survey_sites", ships=surveyors[:1]))
    extracting = {ship for state in obs.of_kind("extraction") for ship in state.all_ships()}
    traders = [ship for ship in obs.classes().get(HAULERS, []) if ship not in extracting]
    if phase.at_least(Phase.EARN) and cfg.earn_trade and traders:
        rules.append(JobRule(job="trade", ships=traders, params={"credit_reserve": cfg.trade_reserve}))
    return DispatcherPolicy(rules=rules, rescan_seconds=cfg.rescan_seconds)


def same_policy(a: DispatcherPolicy, current: dict) -> bool:
    return a.model_dump(mode="json") == DispatcherPolicy.model_validate(current).model_dump(mode="json")
