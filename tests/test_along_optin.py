"""Who trades along trips: operations with `route_trade`, the HQ setting, and the startup script's threshold."""
from datetime import timedelta

from support.hq import running_hq

from actors.contract_plan import ContractPlanState
from actors.extraction import ExtractionState
from actors.operations.params import ContractParams, ExtractionParams, GateParams, SupplyMarketParams
from actors.travel.trading import opted_in
from runtime.actor import StepContext, current_actor
from runtime.clock import FakeClock
from runtime.store import StateStore
from runtime.trade_settings import TradeSettings
from scripts.common.stop_threshold import next_threshold, threshold_actions
from scripts.startup.config import StartupConfig
from scripts.startup.progress import Progress

T0 = FakeClock().now()


class Tree:
    def __init__(self, *states):
        self.states = {s.actor_id: s for s in states}

    def get(self, actor_id):
        return self.states.get(actor_id)


def asked(root, ship: str) -> bool:
    child = ContractPlanState(ship=ship, parent_id=root.actor_id)
    token = current_actor.set(child.actor_id)
    try:
        return opted_in(StepContext(None, FakeClock(), supervisor=Tree(root, child)), ship)
    finally:
        current_actor.reset(token)


def test_the_operation_at_the_root_decides():
    assert asked(ContractPlanState(ship="S-1", route_trade=True), "S-1")
    assert not asked(ContractPlanState(ship="S-1"), "S-1")
    mining = ExtractionState(system="X1-T", sites=[], transports=["S-2"], route_trade=True)
    assert asked(mining, "S-2") and not asked(mining, "S-3")  # an extraction's transports only
    for params in (ContractParams, ExtractionParams, GateParams):
        assert params().route_trade is False
    assert SupplyMarketParams(market="m", good="g", units=1, route_trade=True).route_trade


async def test_the_threshold_is_a_stored_hq_setting():
    store = StateStore.in_memory()
    assert TradeSettings(store.engine).min_stop_profit() == 1
    TradeSettings(store.engine).set_min_stop_profit(500)
    assert TradeSettings(store.engine).min_stop_profit() == 500
    async with running_hq() as hq:
        assert (await hq.http.get("/settings/trading")).json() == {"min_stop_profit": 1}
        assert (await hq.http.put("/settings/trading", json={"min_stop_profit": 70})).status_code == 200
        assert (await hq.http.get("/settings/trading")).json() == {"min_stop_profit": 70}


def test_the_threshold_moves_towards_the_usage_target_without_leaping():
    cfg = StartupConfig()
    assert next_threshold(100, 0.72, cfg) == 100  # near enough
    assert next_threshold(1, 0.8, cfg) == 2 and next_threshold(100, 0.99, cfg) == 150
    assert next_threshold(100, 0.6, cfg) == 80 and next_threshold(100, 0.0, cfg) == 50
    assert next_threshold(1, 0.1, cfg) == 1


class Hq:
    async def min_stop_profit(self):
        return 100

    async def request_share(self, minutes):
        return 0.9


async def test_the_startup_script_starts_at_one_then_moves_once_an_interval():
    cfg, progress = StartupConfig(), Progress(agent="A")
    [first] = await threshold_actions(Hq(), progress, T0, cfg, start=1)
    assert first.command.min_stop_profit == 1
    progress.attempts[first.key] = T0  # as the controller records a sent command
    assert await threshold_actions(Hq(), progress, T0 + timedelta(minutes=5), cfg, start=1) == []
    [moved] = await threshold_actions(Hq(), progress, T0 + timedelta(minutes=10), cfg, start=1)
    assert moved.command.min_stop_profit == 140
    assert await threshold_actions(Hq(), progress, T0 + timedelta(minutes=11), cfg, start=1) == []
