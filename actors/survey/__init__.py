"""
SurveyWaypoint: a ship with a surveyor mount surveys an asteroid-type waypoint again and again, and every survey goes
to the cache, where a mining actor finds the best one for the good it wants (`CacheReader.best_survey`) and the
waypoints rich in a good (`CacheReader.waypoint_yield`).

`SurveyState(ship, waypoint=None, goods=[], max_surveys=None, target_valid=None, min_validity=10 min)`:
- **Where:** `waypoint`, or (None) one the actor picks in the ship's system from the waypoint list (cached up to
  STATIC_MAX_AGE): asteroid types only (`SURVEYABLE_TYPES`), those whose deposit traits suggest the most `goods`
  first (`TRAIT_GOODS`: an approximation, the traits do not list goods), then the nearest; stripped ones last
  (`pick_waypoint`, pure).
- **Phases:** SHIP (`Call(FetchShip)`, fresh) -> SAW_SHIP (no surveyor mount: `SurveyError`, permanent; a waypoint in
  another system too) -> [PICK, after `Call(FetchWaypoints)`] -> TRAVEL (`Call(TravelState(dock=False))`, skipped if
  the ship is there; with `one_way`, `drift_escape`: a far site where no CRUISE escape fits is flown to keeping only
  the fuel to DRIFT out, CRUISE then DRIFT; `trip_seconds` shows the plan's flight time; parked there it needs no
  fuel) -> ARRIVED -> ORBIT (only if the trip did not end in orbit: a refuel stop on the last hop docks) ->
  SURVEY, repeated.
- **SURVEY** checks the stop conditions, waits out the reactor cooldown with `busy_until` (no polling), makes one
  survey request, stores the surveys with `SqlFetchCache.store_surveys` (if the context's cache has it; an upsert by
  signature) and notes the new cooldown. Stops after `max_surveys` survey requests, or once `target_valid` surveys of
  the waypoint (with a deposit of one of `goods`, if given) stay valid for `min_validity` more (counted in the cache,
  plus the ones this actor made, `own`), or runs until cancelled when both are None.
- **Crash safety.** A survey is not idempotent on the server (each request makes new surveys), but repeating one is
  harmless except for the cooldown. Reconcile (in ORBIT and SURVEY, the phases that make direct requests) reads the
  ship (one GET): its position and status send the actor back to TRAVEL or ORBIT if needed, and its `cooldown` is
  waited out before the next survey, so a survey made just before a crash is never followed by a request that hits
  the cooldown. Surveys whose response was lost are simply lost; `surveys_made` / `surveys_found` count only the
  answers seen. A 409 cooldown conflict (4000) is retried after that reconcile.

Priority MOVEMENT: one request per cooldown (about 70 s), and surveys expire, so they should not starve behind
background scouting; it stays below INCOME.
"""
from actors.survey.actor import SurveyWaypoint
from actors.survey.job import survey_job
from actors.survey.pick import SURVEYABLE_TYPES, TRAIT_GOODS, can_survey, pick_waypoint
from actors.survey.state import SurveyState

__all__ = [
    "SURVEYABLE_TYPES", "SurveyState", "SurveyWaypoint", "TRAIT_GOODS", "can_survey", "pick_waypoint", "survey_job",
]
