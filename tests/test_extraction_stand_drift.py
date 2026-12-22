import pytest

from actors.extraction import ExtractionState
from actors.extraction.legs import store_leg, transport_leg
from actors.extraction.site import SiteSpec


@pytest.mark.parametrize("drift", [True, False])
def test_a_stand_by_at_a_site_may_drift_out_as_the_site_allows(drift):
    site = SiteSpec(waypoint="X1-A-B", mode="MINE", drift=drift)
    state = ExtractionState(system="X1-A", sites=[site])
    assert store_leg(state, "S-1", site).task.drift_escape is drift
    assert transport_leg(state, "S-2", site).start.drift_escape is drift
