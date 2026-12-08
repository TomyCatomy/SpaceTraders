"""Writing waypoints and surveys."""
import json
from collections import Counter
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models.fleet.survey import Survey
from runtime.cache.keys import waypoints_list_key
from runtime.cache.store_fleet import _store_snapshot
from runtime.cache.views import SurveyView, system_of
from runtime.cache_tables import (
    SurveyDepositRow,
    SurveyRow,
    WaypointRow,
    WaypointTraitRow,
)


def _store_waypoints(session: Session, request: Any) -> None:
    """
    Upsert the waypoints read. A complete unfiltered list also drops the system's waypoints no longer in it; a
    complete list (filtered or not) records its snapshot; a partial one records none.
    """
    system, waypoints, at = request.system, request.result, request.fetched_at
    symbols = [w.symbol for w in waypoints]
    if request.complete and request.traits is None:
        gone = select(WaypointRow.symbol).where(WaypointRow.system == system, WaypointRow.symbol.not_in(symbols))
        session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint.in_(gone)))
        session.execute(delete(WaypointRow).where(WaypointRow.system == system, WaypointRow.symbol.not_in(symbols)))
    session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint.in_(symbols)))
    for w in waypoints:
        session.merge(WaypointRow(symbol=w.symbol, system=system, type=w.type, x=w.x, y=w.y,
                                  data=w.model_dump_json(), fetched_at=at))
        for trait in {t.symbol for t in w.traits or []}:
            session.add(WaypointTraitRow(waypoint=w.symbol, trait=trait, system=system))
    if request.complete:
        _store_snapshot(session, waypoints_list_key(system, request.traits), waypoints_list_key(system), request)


def _store_survey(session: Session, survey: Survey, at: datetime) -> None:
    system = system_of(survey.symbol)
    goods = survey.goods()
    session.merge(SurveyRow(signature=survey.signature, waypoint=survey.symbol, system=system, size=survey.size,
                            expiration=survey.expiration, deposits=json.dumps(goods),
                            data=json.dumps(survey.to_api()), created_at=at))
    session.execute(delete(SurveyDepositRow).where(SurveyDepositRow.signature == survey.signature))
    for good, count in Counter(goods).items():
        session.add(SurveyDepositRow(signature=survey.signature, good=good, waypoint=survey.symbol, system=system,
                                     count=count, total=len(goods), expiration=survey.expiration))


def _survey_view(row: SurveyRow) -> SurveyView:
    return SurveyView(survey=Survey.model_validate_json(row.data), waypoint=row.waypoint, system=row.system,
                      size=row.size, expiration=row.expiration, deposits=json.loads(row.deposits),
                      created_at=row.created_at)
