"""The command ship after the gate: contracts or trading from the measured contract runs, adopting what HQ runs."""
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from scripts.common.api import AddMembers, AddRule, DeleteRule, DispatcherView, RemoveMembers, ShipInfo, StartOperation
from scripts.common.command import contract_rule
from scripts.expand import ExpandConfig, ExpandProgress
from scripts.expand.command import command_ship
from scripts.expand.hq import Member, Operation
from scripts.expand.look import Look

NOW = datetime(2026, 1, 1, tzinfo=UTC)
CFG = ExpandConfig(command_choice=True)
SHIP = "A-1"


class FakeHq:
    """What `command_ship` reads."""

    def __init__(self, pool=(), rules=(), net=None, leased=(), actors=(), held=(), cargo=0, quote=50_000.0):
        info = ShipInfo(symbol=SHIP, role="COMMAND", frame="FRAME_FRIGATE", system="X1-H", waypoint="X1-H-M",
                        nav_status="DOCKED", cargo_units=cargo, cargo_capacity=40, fuel_capacity=400)
        self.view = DispatcherView(scanned_at=NOW, ships=[info], refused={}, leased=list(leased), held=list(held),
                                   incoming=0, actors=list(actors), operations=[], history=[],
                                   policy={"rules": [r.model_dump(mode="json") for r in rules]})
        members = [Member(ship=s, role="ship") for s in pool]
        self.pools = [Operation(id="p1", kind="trade", status="running", ships=members)] if pool else []
        self.outcomes = [] if net is None else [SimpleNamespace(kind="contract", status="done", actual=net,
                                                              finished_at=NOW - timedelta(minutes=10))]
        self.quote = quote

    async def observation(self):
        return self.view

    async def operations_of(self, kind):
        return self.pools

    async def contract_outcomes(self):
        return self.outcomes

    async def trade_rounds(self, operation_id, since):
        return []

    async def ship_speed(self, symbol):
        return 30

    async def trade_rate(self, *args):
        return self.quote


def rule():
    return contract_rule("startup-contract", 0, True)


async def commands(hq: FakeHq, progress: ExpandProgress | None = None) -> list:
    progress = progress or ExpandProgress(agent="A")
    actions = await command_ship(hq, Look(NOW, "X1-H", 100_000), progress, CFG)
    return [a.command for a in actions if a.command is not None]


def mode(value: str, minutes_ago: float = 60) -> ExpandProgress:
    return ExpandProgress(agent="A", command_mode=value, command_mode_at=NOW - timedelta(minutes=minutes_ago))


async def test_running_contracts_and_a_running_pool_are_adopted_without_a_command():
    contracts, trading = ExpandProgress(agent="A"), ExpandProgress(agent="A")
    assert await commands(FakeHq(rules=[rule()], net=5_000), contracts) == []
    assert await commands(FakeHq(pool=[SHIP, "A-3"], net=-5_000), trading) == []
    assert (contracts.command_mode, trading.command_mode) == ("contract", "trade")


async def test_with_nothing_running_the_measured_runs_decide_at_once():
    [added] = await commands(FakeHq(net=5_000))
    assert isinstance(added, AddRule) and added.rule["do"]["start"]["kind"] == "contract"
    [join] = await commands(FakeHq(pool=["A-3"], net=-5_000))
    assert isinstance(join, AddMembers) and join.ships == [SHIP]
    [start] = await commands(FakeHq(net=-5_000))
    assert isinstance(start, StartOperation) and start.kind == "trade" and start.ships == {"ship": [SHIP]}
    assert await commands(FakeHq(net=-5_000, quote=0)) == []


async def test_losing_contracts_delete_the_rule_and_join_once_the_contract_ended():
    busy = FakeHq(pool=["A-3"], rules=[rule()], net=-5_000, leased=[SHIP])
    [delete] = await commands(busy, mode("contract"))
    assert isinstance(delete, DeleteRule) and delete.rule_id == "startup-contract"
    free = await commands(FakeHq(pool=["A-3"], rules=[rule()], net=-5_000), mode("contract"))
    assert [type(c) for c in free] == [DeleteRule, AddMembers]


async def test_the_dwell_holds_then_an_aged_out_loss_returns_the_ship_to_contracts():
    assert await commands(FakeHq(pool=[SHIP]), mode("trade", 5)) == []
    out = await commands(FakeHq(pool=[SHIP]), mode("trade", 40))
    assert [type(c) for c in out] == [AddRule, RemoveMembers] and out[1].release
    assert [type(c) for c in await commands(FakeHq(pool=[SHIP], cargo=5), mode("trade", 40))] == [AddRule]


async def test_a_held_ship_and_a_rule_disabled_by_hand_are_left_alone():
    assert await commands(FakeHq(held=[SHIP], net=-5_000)) == []
    disabled = rule().model_copy(update={"enabled": False})
    assert await commands(FakeHq(rules=[disabled]), mode("contract")) == []


async def test_by_default_no_contracts_are_brought_back_and_the_ship_is_not_moved():
    for hq in (FakeHq(net=5_000), FakeHq(pool=[SHIP], net=5_000), FakeHq(rules=[rule()], net=-5_000)):
        assert await command_ship(hq, Look(NOW, "X1-H", 100_000), mode("trade"), ExpandConfig()) == []
