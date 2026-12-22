"""The `survey_sites` job: a surveyor's tour of the candidate mining sites."""
from typing import Any

from actors.extraction.candidates import DEFAULT_MAX_DISTANCE, near, survey_candidates, tour_in_reach
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.sequence import SequenceState
from actors.survey import SurveyState


def survey_sites_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> SequenceState | None:
    """
    Survey the candidate mining sites once each with a surveyor: `waypoints` (default: `survey_candidates`, the
    cached asteroids within `max_distance` (default DEFAULT_MAX_DISTANCE) of a market with fewer than `per_site`
    (default 1) valid surveys), `surveys` survey requests per site (default 1), `drift` (alias `one_way`; default
    true: far sites are flown to keeping only the fuel to DRIFT out). Of the default candidates only those in reach
    are toured, the quickest to fly to leading (`tour_in_reach`); explicit `waypoints` are taken as given. Declines
    ships without a surveyor, without a cache, or with no candidate left. `share` [i, n]: every n-th from the i-th.
    `limit`: only the `limit` default candidates whose traits promise most (`most_promising`, covering the `goods`
    first). `near`: a ship symbol; only candidates it flies to within `within` seconds, if there are any.
    `empty_hold`: decline a ship with cargo aboard.
    """
    reader = context.reader
    if not ship.can_survey or reader is None or not hasattr(reader, "survey_count"):
        return None
    if params.get("empty_hold") and ship.cargo_units > 0:
        return None
    drift = params.get("drift", params.get("one_way"))
    surveys, one_way = int(params.get("surveys", 1)), True if drift is None else bool(drift)
    skip = set(context.refused.get("survey_sites", []))  # refused for good before: not tried again
    candidates = [w for w in survey_candidates(
        reader, ship.system, context.now, ship.waypoint, float(params.get("max_distance", DEFAULT_MAX_DISTANCE)),
        int(params.get("per_site", 1))) if w not in skip]
    candidates = near(reader, ship.system, params.get("near"), candidates, float(params.get("within", 1800)))
    index, count = params.get("share") or (0, 1)  # n surveyors split the tour
    waypoints = list(params.get("waypoints") or [])
    if not waypoints:
        waypoints = tour_in_reach(reader, ship.system, ship.symbol, candidates, one_way, count, params.get("limit"),
                                  tuple(params.get("goods") or ()))
    waypoints = waypoints[index::count] or waypoints
    if not waypoints:
        return None
    return SequenceState(ship=ship.symbol, steps=[SurveyState(ship=ship.symbol, waypoint=w, max_surveys=surveys,
                                                              one_way=one_way) for w in waypoints])


JOBS.register("survey_sites", survey_sites_job, "survey candidate mining sites once each, to rank them (params: "
              "waypoints, max_distance, per_site, surveys, drift, share, limit, empty_hold)", wants_context=True)
