"""Targets a job was refused for good are remembered by the dispatcher and skipped; site_unreachable has a fix."""

import pytest
from support.extraction import A1, AST, FAR, SURVEYOR, SYSTEM, T0, seeded_cache

from actors.dispatcher.assign import _remember_refusals
from actors.dispatcher.policy import DispatcherState
from actors.extraction import SiteUnreachable, reach
from actors.extraction.access import SiteAccess
from actors.extraction.reach import site_drift
from actors.jobs import JOBS, JobContext, ShipInfo
from actors.survey import SurveyState
from runtime.state import Status
from runtime.store import StateStore


def _surveyor() -> ShipInfo:
    return ShipInfo(symbol="SV", role="EXCAVATOR", frame="FRAME_DRONE", system=SYSTEM, waypoint=A1,
                    nav_status="DOCKED", cargo_capacity=0, mounts=[SURVEYOR])


def test_a_survey_refused_for_good_is_remembered_and_skipped():
    s = DispatcherState()
    failed = SurveyState(ship="SV", waypoint=AST, status=Status.FAILED, last_error="x", error_code=4222)
    _remember_refusals(s, "survey_sites", failed)
    _remember_refusals(s, "survey_sites", failed)
    assert s.refused == {"survey_sites": [AST]}
    cache = seeded_cache(StateStore.in_memory())
    job = JOBS.get("survey_sites")
    assert job.build(_surveyor(), {}, JobContext(now=T0, cache=cache)) is not None
    assert job.build(_surveyor(), {}, JobContext(now=T0, cache=cache, refused=s.refused)) is None


def test_a_retryable_failure_is_not_remembered():
    s = DispatcherState()
    _remember_refusals(s, "survey_sites", SurveyState(ship="SV", waypoint=AST, status=Status.FAILED,
                                                      last_error="Timeout: slow", error_code=None))
    assert s.refused == {}


def test_site_unreachable_carries_the_request_that_lists_the_reachable_sites(monkeypatch):
    monkeypatch.setattr(reach, "site_access", lambda *a: SiteAccess(ship="D1", how=None, reachable=False))
    cache = seeded_cache(StateStore.in_memory())
    ship = ShipInfo(symbol="D1", role="EXCAVATOR", frame="FRAME_DRONE", system=SYSTEM, waypoint=A1,
                    nav_status="DOCKED", cargo_capacity=0, fuel_capacity=5, mounts=[])
    far = FAR
    with pytest.raises(SiteUnreachable) as raised:
        site_drift(cache.reader, SYSTEM, far, [ship], None)
    fix = raised.value.fix
    assert fix and fix[0].method == "GET" and fix[0].path == f"/systems/{SYSTEM}/extraction-sites?ships=D1"
