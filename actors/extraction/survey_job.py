"""The `survey_sites` job: a surveyor's tour of the candidate mining sites."""
from typing import Any

from actors.extraction.candidates import DEFAULT_MAX_DISTANCE, survey_candidates, tour_in_reach
from actors.extraction.relocation import DEFAULT_RELOCATION, DEFAULT_WITHIN, near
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
    first). `within`: only candidates at most that many seconds' flight from their nearest fuel station, reached from
    where the ship is in at most `relocation` seconds (default DEFAULT_RELOCATION: one trip out from a distant
    shipyard); `near`: a ship symbol; only candidates it too is in range of (if the surveyor itself is then in range of
    none, it goes anyway). Why the job declines: `survey_blocker`.
    `empty_hold`: decline a ship with cargo aboard.
    """
    waypoints = _tour(ship, params, context)
    if isinstance(waypoints, str):
        return None
    surveys = int(params.get("surveys", 1))
    drift = params.get("drift", params.get("one_way"))
    one_way = True if drift is None else bool(drift)
    return SequenceState(ship=ship.symbol, steps=[SurveyState(ship=ship.symbol, waypoint=w, max_surveys=surveys,
                                                              one_way=one_way) for w in waypoints])


def survey_blocker(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> str | None:
    """Why `survey_sites_job` would decline `ship` now; None if it would take it."""
    found = _tour(ship, params, context)
    return found if isinstance(found, str) else None


def _tour(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> list[str] | str:
    """The ship's share of the tour, in order, or why there is none."""
    reader = context.reader
    if not ship.can_survey or reader is None or not hasattr(reader, "survey_count"):
        return "no surveyor mount, or no cache to choose sites from"
    if params.get("empty_hold") and ship.cargo_units > 0:
        return "cargo aboard"
    drift = params.get("drift", params.get("one_way"))
    skip = set(context.refused.get("survey_sites", []))  # refused for good before: not tried again
    candidates = [w for w in survey_candidates(
        reader, ship.system, context.now, ship.waypoint, float(params.get("max_distance", DEFAULT_MAX_DISTANCE)),
        int(params.get("per_site", 1))) if w not in skip]
    index, count = params.get("share") or (0, 1)  # n surveyors split the tour
    waypoints = list(params.get("waypoints") or [])
    if not waypoints:
        if not candidates:
            return "no asteroid near a market still needs a survey"
        ranged = _in_range(reader, ship, params, candidates)
        if not ranged:
            return _out_of_range(params, candidates)
        waypoints = tour_in_reach(reader, ship.system, ship.symbol, ranged, True if drift is None else bool(drift),
                                  count, params.get("limit"), tuple(params.get("goods") or ()))
        if not waypoints:
            return f"cannot get to and away from any of {len(ranged)} candidates without drifting (drift is off)"
    return waypoints[index::count] or waypoints


def _limits(params: dict[str, Any]) -> tuple[float, float]:
    return (float(params.get("within", DEFAULT_WITHIN)), float(params.get("relocation", DEFAULT_RELOCATION)))


def _out_of_range(params: dict[str, Any], candidates: list[str]) -> str:
    within, relocation = _limits(params)
    who = f" for it and {params['near']}" if params.get("near") else ""
    return (f"none of {len(candidates)} unsurveyed asteroids is within {within:.0f} s of a fuel station and "
            f"{max(within, relocation):.0f} s from here{who}")


def _in_range(reader: Any, ship: ShipInfo, params: dict[str, Any], candidates: list[str]) -> list[str]:
    """With `within` or `near`: the candidates in range of both `ship` and the `near` ship. Where the `near` ship has
    some and `ship` none of them, those (it has strayed, and flies back to them)."""
    if "within" not in params and not params.get("near"):
        return candidates
    theirs = near(reader, ship.system, params.get("near"), candidates, *_limits(params))
    both = near(reader, ship.system, ship.symbol, theirs, *_limits(params))
    return both or (theirs if params.get("near") else [])


JOBS.register("survey_sites", survey_sites_job, "survey candidate mining sites once each, to rank them (params: "
              "waypoints, max_distance, per_site, surveys, drift, share, limit, empty_hold)", wants_context=True)
