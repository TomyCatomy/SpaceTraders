"""The `survey` job."""
from datetime import timedelta
from typing import Any

from actors.jobs import JOBS, JobContext, ShipInfo
from actors.survey.pick import DEFAULT_MIN_VALIDITY, DEFAULT_TARGET, pick_waypoint
from actors.survey.state import SurveyState
from runtime.cache import system_of


def survey_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> SurveyState | None:
    """
    Survey with a ship that has a surveyor. Params (all optional): `waypoint` (None: picked in the ship's system, as
    the actor would from the cached waypoints), `goods` (list), `target` (valid surveys wanted, default
    DEFAULT_TARGET; null: survey until cancelled), `min_validity` (seconds, default 600), `max_surveys`,
    `drift` (default true, like extraction's; `one_way` is the old name: a far site is flown to keeping only the
    fuel to DRIFT out where no CRUISE escape fits; false refuses such a site). A named waypoint the ship cannot
    reach and leave even
    drifting raises `SiteUnreachable` (code site_unreachable).
    Declines ships without a surveyor, a waypoint in another system, and, with a cache, when it already holds
    `target` surveys of the waypoint (with a wanted good) valid for `min_validity` more. Without a cached waypoint
    list, a picked waypoint is unknown, so the count is over the whole system.
    """
    if not ship.can_survey:
        return None
    waypoint = params.get("waypoint")
    if waypoint is not None and system_of(waypoint) != ship.system:
        return None
    goods = list(params.get("goods") or [])
    target = params.get("target", DEFAULT_TARGET)
    min_validity = timedelta(seconds=params.get("min_validity", DEFAULT_MIN_VALIDITY.total_seconds()))
    reader = context.reader
    if target is not None and hasattr(reader, "survey_count"):
        where = _survey_scope(reader, ship, waypoint, goods)
        if reader.survey_count(**where, goods=goods, valid_at=context.now + min_validity) >= target:
            return None
    return SurveyState(ship=ship.symbol, waypoint=waypoint, goods=goods, target_valid=target,
                       max_surveys=params.get("max_surveys"), min_validity=min_validity,
                       one_way=_drift(reader, ship, waypoint, params))


def _drift(reader, ship: ShipInfo, waypoint: str | None, params: dict[str, Any]) -> bool:
    """Whether the trip may drift out: the param (default true); with a named site, only when it needs it."""
    from actors.extraction.reach import site_drift  # not at import time: extraction imports this package

    drift = params.get("drift")
    drift = params.get("one_way") if drift is None else drift
    drift = True if drift is None else bool(drift)
    if waypoint is None or reader is None:
        return drift
    return site_drift(reader, ship.system, waypoint, [ship], None if drift else False) and drift


def _survey_scope(reader, ship: ShipInfo, waypoint: str | None, goods: list[str]) -> dict[str, str]:
    """Where the cached surveys count: the waypoint, else the one the actor would pick, else the whole system."""
    if waypoint is not None:
        return {"waypoint": waypoint}
    cached = reader.waypoints(ship.system)
    picked = None if cached is None else pick_waypoint(cached.value, goods, ship.waypoint)
    return {"waypoint": picked} if picked is not None else {"system": ship.system}


JOBS.register("survey", survey_job, "survey an asteroid with a surveyor ship until enough valid surveys are cached "
                                    "(params: waypoint, goods, target, min_validity, max_surveys, drift)",
              wants_context=True)
