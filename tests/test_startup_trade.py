"""The TRADE phase and what follows from it: cargo ships into the pool, the extraction and gate taking ships from it."""
from datetime import timedelta

from support.startup import Y1, config
from support.startup_obs import NOW, observation, parked, pool, progress

from actors.buy_ships import BuyShipsState
from runtime.control import AddMembers, RemoveMembers, StartOperation, StopOperation
from scripts.startup import cargo
from scripts.startup.cargo import CargoOption
from scripts.startup.crew import extraction_crew
from scripts.startup.phases import decide
from scripts.startup.phases.trade import TRADE_POOL, TRADE_READY
from scripts.startup.policy import desired_policy
from scripts.startup.progress import Phase


def trade(spec: str, *running, credits: int = 200_000, **cfg_kwargs):
    held = {s for state in running for s in getattr(state, "ships", [])}  # a pool leases its ships
    obs = observation(spec, credits=credits, running=list(running), leased=held)
    return decide(Phase.TRADE, obs, progress(Phase.TRADE), config(**cfg_kwargs))[-1]


def test_the_first_cargo_ship_is_bought_into_a_new_trade_operation_that_starts_with_it():
    action = trade("FP")
    start = action.command
    assert isinstance(start, StartOperation) and start.kind == "trade" and action.milestone == TRADE_POOL
    (entry,) = start.ships["ship"]
    assert (entry.buy.type, entry.buy.count, entry.buy.credit_reserve) == ("SHIP_LIGHT_SHUTTLE", 1, 40_000)
    assert start.params == {"credit_reserve": 40_000} and start.labels == ["startup", "startup:TRADE"]
    assert entry.buy.shipyard is None  # the cheapest known yard
    assert trade("FP", credits=99_999).waiting


def test_a_cargo_ship_an_older_run_bought_held_starts_the_pool_at_once_and_a_waiting_pool_is_not_started_twice():
    start = trade("FPH")
    assert isinstance(start.command, StartOperation) and start.milestone == TRADE_POOL
    assert [e.ship for e in start.command.ships["ship"]] == ["A-3"]
    assert start.command.params == {"credit_reserve": 40_000}
    waiting = {"id": "p", "kind": "trade", "status": "starting", "labels": [], "started_at": NOW.isoformat()}
    obs = observation("FP", operations={"p": waiting}, running=[BuyShipsState(order={"SHIP_LIGHT_SHUTTLE": 1})])
    assert decide(Phase.TRADE, obs, progress(Phase.TRADE), config())[-1].waiting
    late = observation("FP", operations={"p": {**waiting, "started_at": (NOW - timedelta(minutes=10)).isoformat()}})
    action = decide(Phase.TRADE, late, progress(Phase.TRADE), config())[-1]  # nothing buys for it: start over
    assert isinstance(action.command, StopOperation) and action.command.operation_id == "p"


def test_later_cargo_ships_are_bought_one_at_a_time_for_the_pool_whenever_the_credits_cover_them():
    running = pool("A-3")
    order = trade("FPH", running).command
    assert isinstance(order, AddMembers) and order.operation_id == running.actor_id
    assert [(b.type, b.count, b.credit_reserve) for b in order.buy] == [("SHIP_LIGHT_SHUTTLE", 1, 40_000)]
    assert trade("FPH", running, credits=99_999).waiting  # 60,000 and the 40,000 reserve
    assert not trade("FPH", running, credits=100_000).waiting
    assert trade("FPH", running, BuyShipsState(order={"SHIP_LIGHT_SHUTTLE": 1})).waiting  # one order at a time


def test_with_the_target_trading_the_phase_ends_once_no_order_is_still_handing_a_ship_over():
    running = pool("A-3", "A-4", "A-5")
    assert trade("FPHHH", running, trade_ships=3).waiting is False
    action = trade("FPHHH", running, trade_ships=3)
    assert (action.advance, action.milestone) == (Phase.FLEET, TRADE_READY)
    assert trade("FPHHH", running, BuyShipsState(order={"SHIP_LIGHT_SHUTTLE": 1}), trade_ships=3).waiting
    assert trade("FP", trade_ships=0).advance is Phase.FLEET
    assert trade("FP", cargo_type="SHIP_FANCY").advance is Phase.FLEET  # nothing sold that we could buy


def options(*rows) -> dict[str, CargoOption]:
    return {t: CargoOption(t, price, hold, 15, 300, per_hour) for t, price, hold, per_hour in rows}


def test_the_cargo_type_is_the_best_credits_per_hour_per_credit_unless_configured():
    cfg = config()
    found = options(("SHIP_LIGHT_SHUTTLE", 110_000, 40, 20_000), ("SHIP_LIGHT_HAULER", 300_000, 80, 30_000))
    assert cargo.choose(found, cfg) == "SHIP_LIGHT_SHUTTLE"  # 0.18 an hour per credit against 0.10
    dear = options(("SHIP_LIGHT_SHUTTLE", 110_000, 40, 8_000), ("SHIP_LIGHT_HAULER", 150_000, 80, 20_000))
    assert cargo.choose(dear, cfg) == "SHIP_LIGHT_HAULER"
    assert cargo.choose(dear, config(cargo_type="SHIP_LIGHT_SHUTTLE")) == "SHIP_LIGHT_SHUTTLE"
    idle = options(("SHIP_LIGHT_SHUTTLE", 110_000, 40, 0), ("SHIP_LIGHT_HAULER", 150_000, 80, 0))
    assert cargo.choose(idle, cfg) == "SHIP_LIGHT_HAULER"  # no route pays: the cheapest hold per credit
    assert cargo.choose({}, cfg) == "SHIP_LIGHT_SHUTTLE"


def test_the_extraction_takes_its_transport_from_the_pool_and_the_fleet_buys_only_the_stores():
    cfg = config(pool_transports=1)  # (off by default: the stores and transports are bought)
    assert dict(cfg.extraction_fleet())["SHIP_LIGHT_SHUTTLE"] == 2 and dict(cfg.extraction_fleet(False))[
        "SHIP_LIGHT_SHUTTLE"] == 3
    obs = observation("FPMMVSHHHHH", running=[pool("A-7", "A-8", "A-9", "A-10", "A-11"), *parked(("A-2", Y1))])
    action = decide(Phase.FLEET, obs, progress(Phase.FLEET), cfg)[-1]
    assert action.command.state["order"] == {"SHIP_LIGHT_SHUTTLE": 7}  # the pool's 5 and the 2 stores


def test_a_crew_ship_the_pool_holds_is_taken_out_of_it_before_the_extraction_starts():
    cfg, running = config(pool_transports=1), pool("A-6", "A-7", "A-8", "A-9", "A-10")
    obs = observation("FPMMVHHHHHHH", surveys=3, running=[running], leased={"A-10"})
    crew = extraction_crew(obs, cfg)
    assert crew.params["transports"] == ["A-10"] and crew.params["sites"][0]["store"] == "A-11"
    taking = progress(Phase.EXTRACTION)
    action = decide(Phase.EXTRACTION, obs, taking, cfg)[-1]
    assert isinstance(action.command, RemoveMembers) and action.command.ships == ["A-10"]
    assert taking.pool_target_cut == ["A-10"]  # taken on purpose: the pool's target is cut, the refill buys nothing
    assert action.command.operation_id == running.actor_id and not action.command.release  # held until the start
    gone = observation("FPMMVHHHHHHH", surveys=3, running=[pool("A-6", "A-7", "A-8", "A-9")])
    phase_actions = [a for a in decide(Phase.EXTRACTION, gone, progress(Phase.EXTRACTION), cfg)
                     if not a.key.startswith("refill")]  # (the refill buys the pool's replacement meanwhile)
    assert isinstance(phase_actions[-1].command, StartOperation) and phase_actions[-1].command.kind == "extraction"


def test_the_gate_borrows_its_buyers_from_the_pool_and_buys_none():
    running = pool("A-3", "A-4", "A-5")
    obs = observation("FPHHH", credits=200_000, running=[running], leased={"A-3", "A-4", "A-5"})
    actions = decide(Phase.GATE, obs, progress(Phase.GATE), config(stores=0, transports=0, trade_ships=3))
    state = actions[-1].command.state
    assert (state["kind"], state["buyers"], state["borrow"], state["credit_reserve"]) == ("build_gate", [], 2,
                                                                                         100_000)


def test_the_commands_contract_rule_is_left_out_while_it_trades():
    cfg, obs = config(), observation("FP")
    rules = lambda p: [r.job for r in desired_policy(Phase.TRADE, obs, p, cfg).rules]  # noqa: E731
    assert rules(progress(Phase.TRADE))[0] == "contract"
    trading = progress(Phase.TRADE)
    trading.command_mode = "trade"
    assert "contract" not in rules(trading) and rules(trading)[0] == "station"
    assert desired_policy(Phase.PROBES, obs, trading, cfg).rules[0].job == "contract"  # before TRADE: always
