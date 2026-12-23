"""While an input is scarce the feeders grow: idle trade ships first, then shuttles; borrowed ships go back after."""
from support.startup import GATE, config
from support.startup_obs import NOW, observation, pool, progress

from models.systems.supply_chain import SupplyChain
from scripts.startup.api import AddMembers, BuyEntry, RemoveMembers, RunningActor, SlotEntry, StartOperation
from scripts.startup.feeders import note_loan
from scripts.startup.phases.feed import feed
from scripts.startup.phases.refill import pool_target
from scripts.startup.plan import Maker, build_plan
from scripts.startup.progress import Phase

CHAIN = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON"], "IRON": ["IRON_ORE"]})
MAKERS = {"FAB_MATS": [Maker(market="F52")], "IRON": [Maker(market="H60")]}


def _run():
    run = progress(Phase.GATE)
    run.plan = build_plan(NOW, GATE, {"FAB_MATS": 100}, CHAIN, MAKERS, {})
    return run


def _obs(supply: str, idle: bool = True, **kwargs):
    trading = RunningActor.model_validate({"kind": "multi_ship", "actor_id": "p", "ships": ["A-3", "A-4"],
                                           "idle": ["A-4"] if idle else [],
                                           "template": {"kind": "trade", "system": "X1-TEST"}})
    kwargs.setdefault("running", [trading])
    kwargs.setdefault("leased", {"A-3", "A-4"})
    return observation("FPHH", credits=300_000, gate_needs={"FAB_MATS": 100}, chain=CHAIN, chain_makers=MAKERS,
                       traders={"IRON": {"F52": (False, supply)}}, **kwargs)


def _acts(obs, run, cfg=None):
    return [a for a in feed(obs, run, cfg or config(), Phase.GATE) if a.command is not None]


def test_an_idle_trade_ship_is_borrowed_before_any_is_bought_and_the_pool_is_not_refilled():
    run = _run()
    obs = _obs("SCARCE")
    [loan] = _acts(obs, run)
    assert isinstance(loan.command, RemoveMembers) and loan.command.ships == ["A-4"]
    wanted = pool_target(obs, run, config())
    note_loan(run, loan)
    assert run.borrowed_feeders == ["A-4"] == run.feeders
    assert pool_target(_obs("SCARCE", running=[pool("A-3")]), run, config()) == wanted - 1


def test_past_the_limit_a_shuttle_is_bought_only_while_an_input_is_scarce():
    none = config(feed_haulers=0)
    [order] = _acts(_obs("LIMITED", idle=False), _run(), none)
    assert isinstance(order.command, StartOperation)
    assert isinstance(order.command.ships["command"][0], BuyEntry)
    assert _acts(_obs("MODERATE"), _run(), none) == []


def test_a_borrowed_ship_feeds_the_scarce_input_and_goes_back_once_none_is_scarce():
    run = _run()
    run.borrowed_feeders = run.feeders = ["A-4"]
    free = dict(running=[pool("A-3")], leased={"A-3"}, feeders={"A-4"})
    [order] = _acts(_obs("SCARCE", **free), run)
    assert order.command.ships["command"] == [SlotEntry(ship="A-4")]
    back, *rest = _acts(_obs("MODERATE", **free), run)
    assert isinstance(back.command, AddMembers) and back.command.ships == ["A-4"]
    assert all(isinstance(a.command.ships["command"][0], BuyEntry) for a in rest)
    note_loan(run, back)
    assert run.borrowed_feeders == [] == run.feeders


def test_a_ship_borrowed_to_make_up_the_feeders_is_not_sent_back_before_it_feeds():
    run = _run()
    free = dict(running=[pool("A-3")], leased={"A-3"}, feeders={"A-4"})
    [loan] = _acts(_obs("MODERATE"), run)
    assert loan.borrow == "A-4" and loan.lasting
    note_loan(run, loan)
    [order] = _acts(_obs("MODERATE", **free), run)
    assert order.command.ships["command"] == [SlotEntry(ship="A-4")]
