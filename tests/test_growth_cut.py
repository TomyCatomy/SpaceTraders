"""Shuttles and contracts end together, once the freighters out-earned the shuttles over two hours."""
from datetime import timedelta
from types import SimpleNamespace

from support.growth import CFG, NOW, Hq, hauls, look, progress, ship

from scripts.common.api import DeleteRule, ScrapShip, StopOperation
from scripts.expand import ExpandConfig
from scripts.expand.command import command_ship
from scripts.expand.growth import cut_shuttles

CONTRACT_RULE = {"id": "startup-contract", "match": {"roles": ["COMMAND"]}, "do": {"start": {"kind": "contract"}}}
OWN_RULE = {**CONTRACT_RULE, "id": "expand-contract"}
SCOUT_RULE = {"id": "startup-scout", "match": {"frames": ["FRAME_PROBE"]}, "do": {"start": {"kind": "scout"}}}


def _op(name: str, kind: str, *labels: str):
    return SimpleNamespace(id=name, kind=kind, status="running", labels=list(labels))


def _world(shuttle_profit: int):
    hq = Hq()
    hq.rules = [CONTRACT_RULE, OWN_RULE, SCOUT_RULE]
    hq.ops = {"contract": [_op("c1", "contract")], "trade": [_op("t1", "trade", "expand")],
              "station": [_op("j1", "station", "expand:to:X1-A"), _op("s1", "station")]}
    at = NOW - timedelta(minutes=30)
    hq.rounds = [SimpleNamespace(ship="S1", finished_at=at, actual=shuttle_profit),
                 SimpleNamespace(ship="A-1", finished_at=at, actual=50_000_000)]  # the command ship's do not count
    fleet = [ship("A-1", 40, role="COMMAND"), ship("F1"), ship("S1", 40), ship("S2", 40), ship("P", 0)]
    return hq, fleet


def _state(covered: float):
    state = progress()
    state.growth.covered = covered
    return state


async def test_not_before_two_hours_of_freighters_nor_while_shuttles_earn_more(tmp_path):
    path = hauls(tmp_path / "haul.json", ("F1", 30, 300_000))
    hq, fleet = _world(shuttle_profit=100_000)
    assert await cut_shuttles(hq, look(*fleet), _state(3600), CFG, path) == []
    hq, fleet = _world(shuttle_profit=400_000)
    state = _state(7200)
    assert await cut_shuttles(hq, look(*fleet), state, CFG, path) == [] and state.growth.cut_at is None


async def test_the_cut_ends_contracts_pools_and_shuttles_and_stays_after_a_restart(tmp_path):
    path = hauls(tmp_path / "haul.json", ("F1", 30, 300_000))
    hq, fleet = _world(shuttle_profit=100_000)
    state = _state(7200)
    state.backlog = 9
    actions = await cut_shuttles(hq, look(*fleet, leased=["S2"]), state, CFG, path)
    commands = [a.command for a in actions if a.command]
    assert [c.rule_id for c in commands if isinstance(c, DeleteRule)] == [
        "startup-contract", "expand-contract"]
    assert any("A-1 (the command ship)" in a.text for a in actions)
    assert [c.operation_id for c in commands if isinstance(c, StopOperation)] == ["c1", "t1", "j1"]
    assert [c.ship for c in commands if isinstance(c, ScrapShip)] == ["S1"]  # S2 is busy: next time
    assert state.growth.cut_at == NOW and "trading" in hq.removed and state.backlog is None

    state = type(state).model_validate_json(state.model_dump_json())
    hq.rules, hq.ops, hq.rounds = [SCOUT_RULE], {}, []
    later = await cut_shuttles(hq, look(*fleet, at=NOW + timedelta(hours=1)), state, CFG, path)
    assert [a.command.ship for a in later] == ["S1", "S2"]


async def test_after_the_cut_the_command_ship_is_given_no_contract_rule_again():
    _, fleet = _world(0)
    state = _state(7200)
    state.growth.cut_at = NOW
    assert await command_ship(None, look(*fleet), state, ExpandConfig(command_choice=True)) == []
