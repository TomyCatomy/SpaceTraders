"""The trade pool is kept at `trade_ships` cargo ships from FLEET on: replacements for ships that left it for good."""
from support.startup import config
from support.startup_obs import NOW, observation, pool, progress

from actors.buy_ships import BuyShipsState
from runtime.control import AddMembers
from scripts.startup.actions import Action
from scripts.startup.phases import decide
from scripts.startup.progress import Phase


def refill(phase: Phase, spec: str, *running, credits: int = 200_000, **cfg_kwargs):
    """The refill action (the last one decided; waiting without one); the pool's ships are leased, as live."""
    held = {s for state in running for s in getattr(state, "ships", [])}
    obs = observation(spec, credits=credits, running=list(running), leased=held, gate_complete=phase is Phase.EARN)
    mine = [a for a in decide(phase, obs, progress(phase), config(**cfg_kwargs)) if a.key.startswith("refill")]
    return mine[-1] if mine else Action("none", "no refill decision")


def test_a_ship_the_extraction_took_out_of_the_pool_is_bought_again_into_it():
    running = pool("A-3", "A-4", "A-5", "A-6")  # 5 trade ships wanted, one went to the extraction
    action = refill(Phase.EXTRACTION, "FPHHHHH", running, trade_ships=5)
    order = action.command
    assert isinstance(order, AddMembers) and order.operation_id == running.actor_id and not order.ships
    assert [(b.type, b.count, b.credit_reserve) for b in order.buy] == [("SHIP_LIGHT_SHUTTLE", 1, 40_000)]
    assert action.key.startswith("refill:") and "refill the trade pool" in action.text and "4 of 5" in action.text
    for phase in (Phase.GATE, Phase.EARN):
        assert isinstance(refill(phase, "FPHHHHH", running, credits=300_000, trade_ships=5).command, AddMembers)


def test_a_full_pool_buys_nothing_and_neither_does_a_phase_without_one():
    full = pool("A-3", "A-4", "A-5", "A-6", "A-7")
    assert refill(Phase.GATE, "FPHHHHH", full, trade_ships=5).waiting
    short = pool("A-3", "A-4")
    assert not any(a.key.startswith("refill") for a in decide(
        Phase.TRADE, observation("FPHH", running=[short]), progress(Phase.TRADE), config(trade_ships=5)))
    assert refill(Phase.EXTRACTION, "FPHH", trade_ships=5).waiting  # no pool: nothing to hand a ship to
    assert refill(Phase.EXTRACTION, "FPHH", short, trade_ships=5, pool_refill=False).waiting
    assert refill(Phase.DONE, "FPHH", short, trade_ships=5).waiting


def test_a_ship_on_loan_counts_as_a_member_and_buys_nothing():
    running = pool("A-3", "A-4", "A-5", "A-6")
    running.lent = ["A-7"]  # a contract or the gate borrowed it; it comes back
    assert refill(Phase.GATE, "FPHHHHH", running, trade_ships=5).waiting
    running.lent = []
    assert isinstance(refill(Phase.GATE, "FPHHHHH", running, trade_ships=5).command, AddMembers)


def test_a_lost_ship_is_not_a_member():
    running = pool("A-3", "A-4", "A-5", "A-6", "A-99")  # A-99 is gone from the fleet
    assert isinstance(refill(Phase.GATE, "FPHHHH", running, trade_ships=5).command, AddMembers)


def test_one_order_at_a_time_and_only_with_the_credits_above_the_reserve():
    running = pool("A-3", "A-4", "A-5", "A-6")
    order = BuyShipsState(order={"SHIP_LIGHT_SHUTTLE": 1})
    assert refill(Phase.EXTRACTION, "FPHHHHH", running, order, trade_ships=5).waiting
    assert refill(Phase.EXTRACTION, "FPHHHHH", running, credits=99_999, trade_ships=5).waiting  # 60,000 + 40,000
    assert not refill(Phase.EXTRACTION, "FPHHHHH", running, credits=100_000, trade_ships=5).waiting


def test_the_extraction_fleet_comes_before_the_refill():
    running = pool("A-3", "A-4", "A-5", "A-6")
    obs = observation("FPHHHH", running=[running], leased={"A-3", "A-4", "A-5", "A-6"})  # no drones bought yet
    actions = decide(Phase.FLEET, obs, progress(Phase.FLEET), config(trade_ships=5))
    assert not any(isinstance(a.command, AddMembers) for a in actions)  # the fleet's purchase is a BuyShips actor
    assert any(a.key.startswith("buy:") for a in actions) and actions[-1].key == "refill" and actions[-1].waiting
    assert "extraction fleet comes first" in actions[-1].text


def test_in_the_gate_phase_the_refill_leaves_the_gates_reserve_untouched():
    running = pool("A-3", "A-4", "A-5", "A-6")
    kept = refill(Phase.GATE, "FPHHHHH", running, credits=159_999, trade_ships=5)
    assert kept.waiting and "reserve 100000" in kept.text  # 60,000 + gate_reserve 100,000
    bought = refill(Phase.GATE, "FPHHHHH", running, credits=160_000, trade_ships=5)
    assert bought.command.buy[0].credit_reserve == 100_000 and "the gate's reserve" in bought.text


def test_a_cargo_ship_no_actor_holds_joins_the_pool_once_the_extraction_runs_instead_of_a_purchase():
    running = pool("A-3", "A-4", "A-5", "A-6")
    obs = observation("FPHHHHH", running=[running], leased={"A-3", "A-4", "A-5", "A-6"})  # A-7: a cut-short handover
    before = [a for a in decide(Phase.EXTRACTION, obs, progress(Phase.EXTRACTION), config(trade_ships=5))
              if a.key.startswith("refill")]
    assert isinstance(before[-1].command, AddMembers) and before[-1].command.buy  # it may be a store to come
    started = progress(Phase.GATE, extraction_started=NOW)
    adopt = [a for a in decide(Phase.GATE, obs, started, config(trade_ships=5)) if a.key == "pool:adopt"]
    assert isinstance(adopt[0].command, AddMembers) and adopt[0].command.ships == ["A-7"]


def test_ships_the_script_took_out_on_purpose_cut_the_pool_target_and_buy_nothing():
    running = pool("A-3", "A-4", "A-5", "A-6")  # 5 wanted; A-7 went to the extraction for good
    obs = observation("FPHHHHH", credits=300_000, running=[running], leased={"A-3", "A-4", "A-5", "A-6", "A-7"})
    cut = progress(Phase.GATE, extraction_started=NOW)
    cut.pool_target_cut = ["A-7"]
    mine = [a for a in decide(Phase.GATE, obs, cut, config(trade_ships=5)) if a.key.startswith("refill")]
    assert not any(isinstance(a.command, AddMembers) for a in mine)
    cut.pool_target_cut = []  # the same ship truly lost instead: bought again
    again = [a for a in decide(Phase.GATE, obs, cut, config(trade_ships=5)) if a.key.startswith("refill")]
    assert isinstance(again[-1].command, AddMembers) and again[-1].command.buy


def test_a_ship_taken_for_good_that_comes_back_does_not_cut_the_target_twice():
    running = pool("A-3", "A-4", "A-5", "A-6", "A-7")
    obs = observation("FPHHHHH", credits=300_000, running=[running], leased={"A-3", "A-4", "A-5", "A-6", "A-7"})
    back = progress(Phase.GATE)
    back.pool_target_cut = ["A-7"]  # back in the pool: a member again, so the full target of 5 applies and holds
    assert not any(isinstance(a.command, AddMembers) for a in decide(Phase.GATE, obs, back, config(trade_ships=5)))


def test_the_extraction_takes_no_pool_ships_by_default_so_its_haulers_are_bought():
    assert config().pool_share() == 0
    assert dict(config().extraction_fleet(True))["SHIP_LIGHT_SHUTTLE"] == config().stores + config().transports
