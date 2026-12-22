"""The reads behind the command ship's survey tour: whether it has sites to survey, and whether it has started."""
from typing import TYPE_CHECKING

from actors.extraction import survey_sites_job
from actors.jobs import JobContext
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import MINERS
from scripts.startup.runtime import StartupRuntime

if TYPE_CHECKING:
    from scripts.startup.observe import Observation

COMMAND_SURVEY_RULE = "startup-command-survey"


def survey_limits(obs: "Observation", cfg: StartupConfig) -> dict:
    """Surveys go only where the surveyor and the miners fly to within `site_flight_max` (`survey_sites`)."""
    miners = obs.classes().get(MINERS, [])
    return {"within": cfg.site_flight_max, **({"near": miners[0]} if miners else {})}


def observe_survey(obs: "Observation", rt: StartupRuntime, cfg: StartupConfig) -> None:
    """Fill `obs.command_surveyed` (an operation of the rule exists, running or finished) and `obs.command_targets`
    (the `survey_sites` job would take the command ship; asked of the job itself, so a ship is never taken out of
    the pool for a tour the job declines)."""
    obs.command_surveyed = any(op["origin"]["rule_id"] == COMMAND_SURVEY_RULE
                               for op in rt.dispatcher.operations(finished=True))
    ship = obs.command_ship()
    if cfg.command_surveys <= 0 or ship is None or obs.command_surveyed:
        return
    context = JobContext(now=obs.now, cache=rt.cache, refused={"survey_sites": obs.refused_surveys})
    obs.command_targets = survey_sites_job(
        obs.ships[ship], {"drift": cfg.extraction_drift, **survey_limits(obs, cfg)}, context) is not None
