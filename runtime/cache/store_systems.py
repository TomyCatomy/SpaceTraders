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
    ConstructionRow,
    JumpGateRow,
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
    symbols = [w.symbol for w in request.result]
    if request.complete and request.traits is None:
        _drop_waypoints_not_in(session, request.system, symbols)
    session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint.in_(symbols)))
    _held = session.scalars(select(WaypointRow).where(WaypointRow.symbol.in_(symbols))).all()  # one SELECT for merge()
    for w in request.result:
        _add_waypoint(session, request.system, w, request.fetched_at)
    if request.complete:
        key = waypoints_list_key(request.system, request.traits)
        _store_snapshot(session, key, waypoints_list_key(request.system), request)


def _store_waypoint(session: Session, request: Any, waypoint: Any, at: datetime) -> None:
    """Upsert one waypoint read on its own; list snapshots that hold it then show it (none is made or dropped)."""
    session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint == waypoint.symbol))
    _add_waypoint(session, request.system, waypoint, at)


def _drop_waypoints_not_in(session: Session, system: str, symbols: list[str]) -> None:
    gone = select(WaypointRow.symbol).where(WaypointRow.system == system, WaypointRow.symbol.not_in(symbols))
    session.execute(delete(WaypointTraitRow).where(WaypointTraitRow.waypoint.in_(gone)))
    session.execute(delete(WaypointRow).where(WaypointRow.system == system, WaypointRow.symbol.not_in(symbols)))


def _add_waypoint(session: Session, system: str, w: Any, at: datetime) -> None:
    session.merge(WaypointRow(symbol=w.symbol, system=system, type=w.type, x=w.x, y=w.y,
                              data=w.model_dump_json(), fetched_at=at))
    for trait in {t.symbol for t in w.traits or []}:
        session.add(WaypointTraitRow(waypoint=w.symbol, trait=trait, system=system))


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


def _store_jump_gate(session: Session, request: Any) -> None:
    session.merge(JumpGateRow(symbol=request.waypoint, system=request.system, data=request.result.model_dump_json(),
                              fetched_at=request.fetched_at))


def _store_construction(session: Session, construction: Any, at: datetime) -> None:
    """Keep the newest view of a construction site (an older one is ignored)."""
    row = session.get(ConstructionRow, construction.symbol)
    if row is not None and row.fetched_at > at:
        return
    session.merge(ConstructionRow(symbol=construction.symbol, system=system_of(construction.symbol),
                                  data=construction.model_dump_json(), fetched_at=at))
