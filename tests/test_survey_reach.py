"""Survey reach: drift by default, unreachable sites refused, only surveyable types, prefer_goods."""
import pytest
from support.far_site import FAR, far_extraction, far_seeded, far_world
from support.prospects import cache_ship

from actors.extraction import survey_candidates
from actors.extraction.legs import surveyor_leg
from actors.jobs import JobContext, ShipInfo
from actors.operations.params import SurveyParams
from actors.survey import SURVEYABLE_TYPES, survey_job
from runtime.store import StateStore


def _setup():
    server, cache = far_world(), far_seeded(StateStore.in_memory())
    cache_ship(cache, server, "SV", server.clock.now())
    ship = ShipInfo(symbol="SV", role="SURVEYOR", frame="FRAME_DRONE", system="X1-TEST", waypoint="X1-TEST-A1",
                    nav_status="DOCKED", mounts=["MOUNT_SURVEYOR_I"], fuel_capacity=80, cargo_capacity=0)
    return ship, JobContext(cache=cache, now=server.clock.now())


def test_the_survey_kind_drifts_by_default():
    assert SurveyParams().drift is True
    ship, context = _setup()
    assert survey_job(ship, {"waypoint": FAR, "target": None}, context).one_way is True
    assert survey_job(ship, {"waypoint": FAR, "target": None, "one_way": True}, context).one_way is True


def test_a_far_site_without_drift_is_refused():
    ship, context = _setup()
    with pytest.raises(ValueError, match="drift is off"):
        survey_job(ship, {"waypoint": FAR, "drift": False}, context)


def test_asteroid_bases_are_not_surveyable():
    assert "ASTEROID_BASE" not in SURVEYABLE_TYPES
    _, context = _setup()
    assert survey_candidates(context.reader, "X1-TEST", context.now) is not None


def test_the_surveyor_leg_keeps_surveys_with_the_preferred_goods():
    state = far_extraction(surveyor="SV", prefer_goods=["IRON_ORE"])
    leg = surveyor_leg(state, "SV", state.sites[0])
    assert leg.task.goods == ["IRON_ORE"]
