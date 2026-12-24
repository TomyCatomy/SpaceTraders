"""Trading along trips is off by default, and a restarted expand script turns it off in what HQ already holds."""
from types import SimpleNamespace

from actors.operations.kinds import OPERATION_KINDS
from actors.operations.params import ContractParams, ExtractionParams, GateParams, SupplyMarketParams, live_fields
from scripts.common.api import UpdateOperation, UpdateRule
from scripts.expand import ExpandConfig
from scripts.expand.hq import Operation
from scripts.expand.route_trade import KINDS, trading_off

RULE = {"id": "c", "match": {"roles": ["COMMAND"]},
        "do": {"start": {"kind": "contract", "params": {"borrow": 0, "route_trade": True}}}}


class Hq:
    async def observation(self):
        return SimpleNamespace(policy={"rules": [RULE]})

    async def operations_of(self, kind):
        return [Operation(id=f"{kind}-1", kind=kind, status="running")]

    async def operation_params(self, operation_id):
        return {"route_trade": operation_id == "gate-1"}


async def test_stored_rules_and_running_operations_stop_trading_along_trips():
    assert ExpandConfig().route_trade is False
    rule, operation = [a.command for a in await trading_off(Hq(), ExpandConfig())]
    assert isinstance(rule, UpdateRule) and rule.changes["do"]["start"]["params"] == {"borrow": 0}
    assert isinstance(operation, UpdateOperation) and operation.params == {"route_trade": False}
    assert await trading_off(Hq(), ExpandConfig(route_trade=True)) == []


def test_route_trade_can_change_while_an_operation_runs():
    for model in (ContractParams, ExtractionParams, GateParams, SupplyMarketParams):
        assert "route_trade" in live_fields(model)
    assert set(KINDS) <= set(OPERATION_KINDS)
