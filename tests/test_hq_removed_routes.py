"""The routes the operations redesign replaced are gone (step 9): each answers 404 (or 405 where the path exists)."""
import pytest
from support.hq import running_hq

REMOVED = [
    ("GET", "/pools"), ("GET", "/pools/x"), ("POST", "/pools"), ("POST", "/pools/x/ships"),
    ("POST", "/pools/x/ships/remove"), ("POST", "/pools/x/ships/move"),
    ("GET", "/extractions"), ("GET", "/extractions/x"), ("POST", "/extractions/x/ships"),
    ("POST", "/extractions/x/ships/remove"), ("POST", "/extractions/x/ships/move"),
    ("POST", "/extractions/x/sites/W"), ("POST", "/extractions/x/sites/W/remove"),
    ("POST", "/actors/x/pause"), ("POST", "/actors/x/resume"), ("POST", "/actors/x/cancel"), ("POST", "/commands"),
    ("POST", "/ships/hold"), ("POST", "/ships/release"), ("POST", "/ships/SHIP-1/assign"), ("GET", "/ships"),
    ("GET", "/policy"), ("PUT", "/policy"), ("GET", "/jobs"), ("POST", "/dispatcher/rescan"),
]


@pytest.mark.parametrize("method, path", REMOVED)
async def test_a_replaced_route_is_gone(method, path):
    async with running_hq() as hq:
        response = await hq.http.request(method, path, json={})
        assert response.status_code in (404, 405), (method, path, response.status_code)
