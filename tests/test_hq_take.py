"""`take` on POST /operations lets a ship mid-cycle finish it and says so in the response."""
from types import SimpleNamespace

from hq.operation_fixes import StartBody, take_ships
from runtime.control import CommandResult


def _hq(finishing: list[str]):
    sent = []

    async def execute(command):
        sent.append(command)
        return CommandResult(ok=True, ships=command.ships, finishing=finishing)

    view = {"symbol": "SHIP-1", "state": "working", "operation_id": "op-1", "lent": False}
    hq = SimpleNamespace(dispatcher=SimpleNamespace(fleet_ship=lambda s: view, execute=execute))
    return hq, sent


def _body() -> StartBody:
    return StartBody(kind="station", ships={"ship": ["SHIP-1"]}, params={"waypoint": "X1-A-B"}, take=True)


async def test_a_ship_mid_cycle_is_asked_to_finish_it_and_the_refusal_says_so():
    hq, sent = _hq(["SHIP-1"])
    refused = await take_ships(hq, _body())
    assert sent[0].finish_task is True
    assert refused.code == "ships_finishing" and refused.finishing == ["SHIP-1"]
    assert "finish their cycle" in refused.error
    assert refused.fix[0].path == "/operations" and refused.fix[0].body["take"] is True


async def test_ships_free_at_once_let_the_start_go_ahead():
    hq, _ = _hq([])
    assert await take_ships(hq, _body()) is None
