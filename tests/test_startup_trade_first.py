"""Trading comes first: side jobs give ships back while trades wait, more are bought, and none is left held."""
from support.startup import config
from support.startup_obs import NOW, observation, pool, progress

from actors.supply_market import SupplyPlanState
from scripts.common.api import AddMembers, RunningActor
from scripts.common.earning.sizing import Sizing
from scripts.startup.income import Income
from scripts.startup.phases.feed_crew import give_back, once_per_ship
from scripts.startup.phases.refill import refill
from scripts.startup.policy import contract_rule
from scripts.startup.progress import Phase

TRADERS = ("A-3", "A-4", "A-5", "A-6", "A-7")


def _pool(*ships: str, idle=()):
    return RunningActor.model_validate({"kind": "multi_ship", "actor_id": "p", "ships": list(ships),
                                        "idle": list(idle), "template": {"kind": "trade", "system": "X1-TEST"}})


def _obs(spec: str, running, rate: float = 40_000, **kwargs):
    return observation(spec, credits=900_000, running=running, income=Income(trade_rate=rate),
                       gate_complete=False, **kwargs)


def _run(feeders=(), borrowed=()):
    run = progress(Phase.GATE, extraction_started=NOW, mining_started=NOW)
    run.feeders, run.borrowed_feeders = list(feeders), list(borrowed)
    return run


def test_free_feeders_nothing_waits_for_return_to_the_pool_bought_or_borrowed():
    run = _run(["A-4", "A-5", "A-6"], ["A-4"])
    obs = _obs("FPHHHH", [_pool("A-3", idle=["A-3"])], feeders={"A-4", "A-5", "A-6"}, leased={"A-3"})
    back = give_back(obs, run, config(), scarce=False, waiting=1)
    assert [a.returned for a in back] == ["A-4", "A-6"]  # one stays for the waiting feed
    assert all(isinstance(a.command, AddMembers) and a.command.operation_id == "p" for a in back)


def test_while_trades_wait_feeding_keeps_no_ship_the_pool_is_short_of():
    run = _run(["A-4", "A-5"])
    obs = _obs("FPHHH", [_pool("A-3")], feeders={"A-4", "A-5"}, leased={"A-3"})
    assert [a.returned for a in give_back(obs, run, config(), True, waiting=2)] == ["A-4", "A-5"]
    assert give_back(obs, run, config(trade_ships=1), True, waiting=2) == []


def test_another_trader_is_bought_only_while_the_measured_size_wants_one_and_it_pays_back():
    held, run = set(TRADERS), _run()

    def bought(size: int | None = None, adds: float = 30_000):
        run.pool_size = size
        obs = _obs("FPHHHHH", [pool(*TRADERS)], leased=held)
        obs.sizing = Sizing((adds,) * 6, 6, 6, 1.0, 0.0, 0.0, 6, 20)
        return refill(obs, run, config(), Phase.GATE)

    [order] = bought(size=6)
    assert isinstance(order.command, AddMembers) and order.command.buy and order.wants
    assert bought(size=5) == [] and bought() == []  # enough, or not judged yet (`trade_ships`)
    [refused] = bought(size=6, adds=0)
    assert refused.waiting and not refused.wants


def test_a_ship_nobody_holds_joins_the_pool_even_when_the_pool_is_full():
    obs = _obs("FPHHHHHH", [pool(*TRADERS)], leased=set(TRADERS))  # A-8: left held by an earlier command
    [adopt] = refill(obs, _run(), config(), Phase.GATE)
    assert adopt.key == "pool:adopt" and adopt.command.ships == ["A-8"]


def test_a_ship_a_feed_takes_is_not_also_sent_back():
    run = _run(["A-4"])
    obs = _obs("FPHH", [_pool("A-3", idle=["A-3"])], feeders={"A-4"}, leased={"A-3"})
    obs.running = [*obs.running, SupplyPlanState(ship="A-9", market="M", good="G", units=1)]
    [back] = give_back(obs, run, config(), False, 0)
    assert once_per_ship([back, back]) == [back]


def test_a_contract_borrows_no_pool_ship():
    assert contract_rule(config()).do.start.params == {"borrow": 0, "route_trade": True}


def test_no_ship_is_kept_back_for_a_store_while_the_mining_site_is_still_to_come():
    run = progress(Phase.GATE, extraction_started=NOW)  # mining not started, miners owned
    obs = _obs("FPMHHHHHH", [pool("A-4", "A-5", "A-6", "A-7", "A-8")], leased={"A-4", "A-5", "A-6", "A-7", "A-8"})
    [adopt] = refill(obs, run, config(), Phase.GATE)
    assert adopt.command.ships == ["A-9"]
