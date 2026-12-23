"""The reads behind the command ship's survey tour: whether it has sites to survey, and whether it has started."""
from typing import TYPE_CHECKING

from scripts.startup.api import HqClient
from scripts.startup.config import StartupConfig
from scripts.startup.fleet import MINERS, SURVEYORS

if TYPE_CHECKING:
    from scripts.startup.observe import Observation

COMMAND_SURVEY_RULE = "startup-command-survey"


def survey_limits(obs: "Observation", cfg: StartupConfig) -> dict:
    """Surveys go only where the surveyor and the miners are in range (`survey_sites`: `site_flight_max` from the
    site's fuel station, one relocation of `site_relocation_max` to get there)."""
    miners = obs.classes().get(MINERS, [])
    limits = {"within": cfg.site_flight_max, "relocation": cfg.site_relocation_max}
    return {**limits, **({"near": miners[0]} if miners else {})}


async def observe_survey(obs: "Observation", hq: HqClient, cfg: StartupConfig) -> None:
    """With no survey cached, fill `obs.survey_blocked` (why an idle surveyor is given no tour), then
    `obs.command_surveyed` (an operation of the rule exists, running or finished) and `obs.command_targets`
    (the `survey_sites` job would take the command ship; HQ asks the job itself, so a ship is never taken out of
    the pool for a tour the job declines)."""
    if not obs.surveys:
        await _observe_blocked(obs, hq, cfg)
    obs.command_surveyed = any(op["origin"]["rule_id"] == COMMAND_SURVEY_RULE for op in obs.history)
    ship = obs.command_ship()
    if cfg.command_surveys <= 0 or ship is None or obs.command_surveyed:
        return
    obs.command_targets = (await hq.survey_tour(ship, drift=cfg.extraction_drift, **survey_limits(obs, cfg))).takes


async def _observe_blocked(obs: "Observation", hq: HqClient, cfg: StartupConfig) -> None:
    for ship in obs.classes().get(SURVEYORS, [])[:cfg.surveyors]:
        if ship not in obs.leased:
            tour = await hq.survey_tour(ship, drift=cfg.extraction_drift, **survey_limits(obs, cfg))
            if not tour.takes:
                obs.survey_blocked[ship] = tour.reason or "no reason given"
