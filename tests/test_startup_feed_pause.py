"""No feed at a loss into a maker whose supply of the input is HIGH or ABUNDANT; profitable ones go on."""
from support.startup import GATE, config
from support.startup_obs import NOW, observation, progress

from models.systems.supply_chain import SupplyChain
from scripts.startup.api import Price, StartOperation, UpdateOperation
from scripts.startup.phases import decide
from scripts.startup.plan import Maker, build_plan
from scripts.startup.plan.worth import load_profit
from scripts.startup.progress import Phase

CHAIN = SupplyChain(exportToImportMap={"FAB_MATS": ["IRON"], "IRON": ["IRON_ORE"]})
MAKERS = {"FAB_MATS": [Maker(market="X1-TEST-Y1", supply="HIGH")], "IRON": [Maker(market="X1-TEST-Y2", supply="HIGH")]}
MAKER, SELLER = "X1-TEST-Y1", "X1-TEST-Y2"
KEY = f"feed:{MAKER}:IRON"


def _quotes(supply: str, sell: int, buy: int) -> dict:
    return {(MAKER, "IRON"): Price(market=MAKER, good="IRON", purchase_price=sell * 2, sell_price=sell, supply=supply,
                                   listing="IMPORT"),
            (SELLER, "IRON"): Price(market=SELLER, good="IRON", purchase_price=buy, sell_price=1, listing="EXPORT")}


def _actions(quotes: dict, spec: str = "FPH", **kwargs):
    run = progress(Phase.GATE)
    run.plan = build_plan(NOW, GATE, {"FAB_MATS": 100}, CHAIN, MAKERS, {})
    obs = observation(spec, credits=300_000, gate_needs={"FAB_MATS": 100}, chain=CHAIN, quotes=quotes, **kwargs)
    return [a for a in decide(Phase.GATE, obs, run, config()) if a.key.startswith(("feed:", "pause:", "priced:"))]


def _started(actions):
    return [a.command for a in actions if isinstance(a.command, StartOperation)]


def test_a_load_counts_the_fuel_of_the_round_trip():
    assert load_profit(110, 100, 10, 0) == 100
    assert load_profit(100, 100, 40, 14.1) == -28
    assert load_profit(101, 100, 40, 30, fuel_price=200) == -80


def test_a_losing_feed_into_a_high_or_abundant_maker_is_paused_and_says_why():
    for supply in ("HIGH", "ABUNDANT"):
        actions = _actions(_quotes(supply, sell=90, buy=100))
        assert not _started(actions)
        [pause] = [a for a in actions if a.key == f"pause:{KEY}"]
        assert pause.waiting and supply in pause.text and "lose" in pause.text


def test_a_profitable_feed_into_a_high_maker_goes_on_without_a_loss_allowance():
    [order] = _started(_actions(_quotes("HIGH", sell=150, buy=100)))
    assert order.params["market"] == MAKER and order.params["max_loss_per_unit"] == 0


def test_below_high_a_feed_may_still_lose():
    [order] = _started(_actions(_quotes("MODERATE", sell=90, buy=100)))
    assert order.params["max_loss_per_unit"] == config().feed_loss_per_unit


def _running(loss: int):
    state = {"kind": "supply_plan", "actor_id": "s1", "ship": "A-3", "market": MAKER, "good": "IRON",
             "source": "buy", "max_loss_per_unit": loss}
    from scripts.startup.api import RunningActor
    return dict(running=[RunningActor.model_validate(state)],
                operations={"s1": {"id": "s1", "kind": "supply_market", "status": "running",
                                   "labels": ["startup", "startup:feed:IRON"]}})


def test_a_running_feed_that_would_lose_into_a_high_maker_gets_no_loss_allowance():
    actions = _actions(_quotes("HIGH", sell=90, buy=100), **_running(200))
    [change] = [a.command for a in actions if isinstance(a.command, UpdateOperation)]
    assert change.operation_id == "s1" and change.params == {"max_loss_per_unit": 0}
    for quotes, loss in ((_quotes("HIGH", 150, 100), 200), (_quotes("MODERATE", 90, 100), 200),
                         (_quotes("HIGH", 90, 100), 0)):
        assert not [a for a in _actions(quotes, **_running(loss)) if isinstance(a.command, UpdateOperation)]


def _dear(fab_price: int) -> dict:
    """Seen live: IRON asks far more than the maker pays (384 against 151), while FAB_MATS got dear."""
    fab = Price(market=MAKER, good="FAB_MATS", purchase_price=fab_price, sell_price=1, listing="EXPORT")
    return {**_quotes("MODERATE", sell=151, buy=384), (MAKER, "FAB_MATS"): fab}


def test_a_feed_that_could_buy_nothing_is_not_started_and_says_why():
    actions = _actions(_dear(2_500), resting={"FAB_MATS": 2_500})
    assert not _started(actions)
    [why] = [a for a in actions if a.key == f"priced:{KEY}"]
    assert why.waiting and "over the 200" in why.text


def test_the_loss_a_feed_may_take_grows_with_what_the_material_costs_above_resting():
    [order] = _started(_actions(_dear(3_900), resting={"FAB_MATS": 1_200}))
    assert order.params["max_loss_per_unit"] == round(config().feed_premium_share * 2_700)


def test_a_material_is_worth_feeding_at_what_it_costs_now_not_at_its_resting_price():
    from scripts.startup.feed_needs import feed_needs
    run = progress(Phase.GATE)
    run.plan = build_plan(NOW, GATE, {"FAB_MATS": 134}, CHAIN, MAKERS, {})
    cfg = config(feed_min_value=200_000)
    for price, needed in ((1_234, 0), (3_900, 134)):
        obs = observation("FPH", gate_needs={"FAB_MATS": 134}, quotes=_dear(price), resting={"FAB_MATS": 1_234})
        assert feed_needs(obs, run, cfg) == {"FAB_MATS": needed}
