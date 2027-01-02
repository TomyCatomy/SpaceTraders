"""After the first freighter: two shuttles sold while the request limit is reached, the contract task last."""
from datetime import timedelta
from types import SimpleNamespace

from support.growth import CFG, NOW, Hq, group, look, progress, ship

from scripts.common.api import DeleteRule, RemoveMembers, ScrapShip, StopOperation
from scripts.expand import ExpandConfig
from scripts.expand.command import command_ship
from scripts.expand.growth import shed_shuttles, watch

CONTRACT_RULE = {"id": "startup-contract", "match": {"roles": ["COMMAND"]}, "do": {"start": {"kind": "contract"}}}
SCOUT_RULE = {"id": "startup-scout", "match": {"frames": ["FRAME_PROBE"]}, "do": {"start": {"kind": "scout"}}}


def _op(name: str, kind: str, *ships: str):
    return SimpleNamespace(id=name, kind=kind, status="running", labels=[],
                           ships=[SimpleNamespace(ship=s) for s in ships])


def _hq(share: float = 0.95, trading=("S1", "S2", "S3"), contract=()):
    hq = Hq()
    hq.share = share
    hq.rules = [CONTRACT_RULE, SCOUT_RULE]
    hq.ops = {"trade": [_op("t1", "trade", *trading)], "contract": [_op("c1", "contract", *contract)]}
    return hq


def _fleet(*shuttles: str):
    return [ship("A-1", 40, role="COMMAND"), ship("F1"), *(ship(s, 40) for s in shuttles), ship("P", 0)]


def _state():
    state = progress()
    state.growth.freighter_at = NOW - timedelta(hours=1)
    return state


def _commands(actions, kind):
    return [a.command for a in actions if isinstance(a.command, kind)]


async def test_nothing_before_the_first_freighter_nor_within_the_request_limit():
    fleet, state = _fleet("S1", "S2"), progress()
    assert await shed_shuttles(_hq(), look(*fleet), state, CFG) == []
    assert await shed_shuttles(_hq(share=0.9), look(*fleet), _state(), CFG) == []


async def test_the_first_freighter_is_noted_from_the_fleet_or_the_ledger(tmp_path):
    state, hq = progress(), Hq()
    await watch(hq, look(), state, CFG, tmp_path / "haul.json")
    assert state.growth.freighter_at is None
    hq.groups = [group(units=1, kind="SHIP_PURCHASE", good=CFG.freighter_type)]  # not delivered yet
    await watch(hq, look(), state, CFG, tmp_path / "haul.json")
    assert state.growth.freighter_at == NOW


async def test_two_are_sold_out_of_their_pool_then_scrapped_and_the_rule_sleeps_an_hour():
    hq, state = _hq(), _state()
    fleet = _fleet("S1", "S2", "S3")
    seen = look(*fleet, leased=["S1", "S2", "S3"])
    actions = await shed_shuttles(hq, seen, state, CFG)
    out = _commands(actions, RemoveMembers)
    assert [(c.ships, c.release, c.finish_task) for c in out] == [(["S1"], True, True), (["S2"], True, True)]
    assert state.growth.selling == ["S1", "S2"] and {"S1", "S2"} <= seen.leased

    state = type(state).model_validate_json(state.model_dump_json())  # restarted
    hq.ops["trade"] = [_op("t1", "trade", "S3")]
    seen = look(*fleet, at=NOW + timedelta(minutes=20), leased=["S2", "S3"])  # S2 still finishes its trade
    actions = await shed_shuttles(hq, seen, state, CFG)
    assert [c.ship for c in _commands(actions, ScrapShip)] == ["S1"] and "S1" in seen.leased
    assert _commands(actions, DeleteRule) == []  # dormant, and contracts go on

    hq.ops["trade"] = []
    later = look(*_fleet("S3"), at=NOW + timedelta(minutes=61))
    actions = await shed_shuttles(hq, later, state, CFG)
    assert state.growth.selling == ["S3"] and [c.ship for c in _commands(actions, ScrapShip)] == ["S3"]


async def test_a_held_one_is_left_alone():
    hq, state = _hq(trading=()), _state()
    seen = look(*_fleet("S1", "S2"))
    seen.held = {"S1"}
    await shed_shuttles(hq, seen, state, CFG)
    assert state.growth.selling == ["S2"]


async def test_the_contract_shuttle_goes_only_when_no_other_is_left_and_the_contracts_with_it():
    hq, state = _hq(trading=(), contract=("C",)), _state()
    await shed_shuttles(hq, look(*_fleet("C", "S1", "S2", "S3")), state, CFG)
    assert state.growth.selling == ["S1", "S2"] and state.growth.cut_at is None
    actions = await shed_shuttles(hq, look(*_fleet("C", "S3"), at=NOW + timedelta(hours=1)), state, CFG)
    assert state.growth.selling == ["S3", "C"] and state.growth.cut_at
    assert [c.rule_id for c in _commands(actions, DeleteRule)] == ["startup-contract"]
    assert [c.operation_id for c in _commands(actions, StopOperation)] == ["c1"]


async def test_the_command_ships_contracts_end_once_no_shuttle_is_left():
    hq, state = _hq(trading=(), contract=("A-1",)), _state()
    await shed_shuttles(hq, look(*_fleet("S1")), state, CFG)
    assert state.growth.selling == ["S1"] and state.growth.cut_at is None and "trading" not in hq.removed
    actions = await shed_shuttles(hq, look(*_fleet(), at=NOW + timedelta(hours=1)), state, CFG)
    assert state.growth.cut_at and _commands(actions, DeleteRule) and "trading" in hq.removed
    assert _commands(actions, ScrapShip) == []  # never the command ship
    assert await command_ship(None, look(*_fleet()), state, ExpandConfig(command_choice=True)) == []

    hq.rules, hq.ops = [SCOUT_RULE], {}
    assert _commands(await shed_shuttles(hq, look(*_fleet(), at=NOW + timedelta(hours=3)), state, CFG),
                     DeleteRule) == []
