"""A tick's look over HQ's API: what HQ's answers become on the script's side."""
import httpx

from scripts.startup.api import HqClient


def client(answers: dict) -> HqClient:
    def answer(request: httpx.Request) -> httpx.Response:
        status, body = answers[request.url.path]
        return httpx.Response(status, json=body)
    return HqClient("http://hq", httpx.MockTransport(answer))


async def test_a_waypoint_keeps_whether_it_is_under_construction():
    point = {"type": "JUMP_GATE", "x": 1, "y": 2, "traits": ["MARKETPLACE"]}
    hq = client({"/systems/X1-TEST/waypoints": (200, [{**point, "symbol": "X1-TEST-G", "under_construction": False},
                                                      {**point, "symbol": "X1-TEST-H", "under_construction": None}])})
    built, unsaid = await hq.waypoints("X1-TEST")
    assert built.isUnderConstruction is False and unsaid.isUnderConstruction is None
    assert [t.symbol for t in built.traits] == ["MARKETPLACE"]


async def test_nothing_read_yet_is_none():
    missing = (404, {"code": "not_cached"})
    hq = client({"/agent": missing, "/supply-chain": missing, "/systems/X1-TEST/waypoints": (200, [])})
    assert await hq.agent() is None and await hq.supply_chain() is None and await hq.waypoints("X1-TEST") is None
