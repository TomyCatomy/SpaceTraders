"""The extractor check times a ship's whole flight to its site, not only the leg it is flying."""
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest
from support.startup_obs import NOW

from scripts.startup.checks import observe_extraction as seen


@pytest.mark.parametrize(("status", "heading", "rest", "whole"), [
    ("IN_TRANSIT", "STOP", 5000.0, 6200.0),  # a leg of 1200 s, then the rest
    ("IN_TRANSIT", "SITE", 5000.0, 1200.0),  # the last leg
    ("IN_ORBIT", "STOP", 5000.0, 5000.0),
    ("IN_TRANSIT", "STOP", None, None),  # the rest cannot be planned
])
def test_the_flight_is_the_leg_flown_plus_the_rest(monkeypatch, status, heading, rest, whole):
    route = NS(departureTime=NOW, arrival=NOW + timedelta(seconds=1200), destination=NS(symbol=heading))
    ship = NS(nav=NS(status=status, route=route), fuel=NS(current=50))
    monkeypatch.setattr(seen, "craft_of", lambda *_: None)
    monkeypatch.setattr(seen, "flight_seconds", lambda *_: rest)
    reader = NS(ship=lambda _: NS(value=ship))
    assert seen._flight(reader, {}, [], "A-1", NS(waypoint="SITE", drift=True)) == whole
