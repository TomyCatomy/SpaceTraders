"""Siphon drones beyond the first: bought through the budget, joined to the running extraction, idle transports."""
from datetime import timedelta

from support.startup import config
from support.startup_obs import NOW, Y2, observation, parked, progress

from actors.extraction import ExtractionState, SiteSpec
from scripts.startup.api import AddMembers
from scripts.startup.phases.siphons import siphons
from scripts.startup.progress import Phase

GAS = "X1-TEST-GAS"


def look(spec: str, extractors: list[str], transports=("A-9",), needed: int = 1, leased=(), **kwargs):
    op = ExtractionState(sites=[SiteSpec(waypoint=GAS, mode="SIPHON", extractors=extractors)],
                         transports=list(transports), sizing={"needed_ships": needed})
    held = {*extractors, *transports, *leased, "A-2"}
    return observation(spec, running=[op, *parked(("A-2", Y2))], leased=held, scanned_at=NOW, **kwargs)


def decided(obs, run=None, phase=Phase.GATE):
    return siphons(obs, run or progress(phase), config(siphons=3), phase)


def test_the_default_is_three_siphon_drones():
    assert config().__class__().siphons == 3


def test_the_missing_drones_are_bought_and_a_refused_purchase_is_asked_again():
    obs, run = look("FPS", ["A-3"], credits=200_000), progress(Phase.GATE)
    [order] = decided(obs, run)
    assert order.command.state["order"] == {"SHIP_SIPHON_DRONE": 3}
    obs.ship_room = lambda: 0  # the budget holds it back
    [held] = decided(obs, run)
    assert held.waiting and "budget" in held.text
    obs.ship_room, run.attempts[order.key] = None, NOW
    obs.scanned_at = obs.now = NOW + timedelta(seconds=config().buy_retry + 1)  # the order ended without a ship
    assert decided(obs, run)[0].command is not None


def test_free_drones_join_the_running_site():
    [action] = decided(look("FPSSS", ["A-3"]))
    order = action.command
    assert isinstance(order, AddMembers) and (order.role, order.site, order.ships) == ("extractor", GAS, ["A-4", "A-5"])


def test_an_idle_hauler_is_added_only_when_the_sizing_asks_and_none_is_bought():
    crew = ["A-3", "A-4", "A-5"]
    obs = look("FPSSSHHHH", crew, needed=2)
    [action] = decided(obs)
    assert (action.command.role, action.command.ships) == ("transport", ["A-6"])
    assert decided(look("FPSSSH", crew, transports=["A-6"], needed=2)) == []  # none idle
    assert decided(look("FPSSSHH", crew, transports=["A-6"], needed=1)) == []  # enough


def test_nothing_without_a_running_gas_site_or_before_the_extraction():
    assert siphons(observation("FPS"), progress(Phase.GATE), config(siphons=3), Phase.GATE) == []
    assert decided(look("FPS", ["A-3"]), phase=Phase.FLEET) == []


def test_no_idle_ship_becomes_a_transport_while_trades_wait():
    from support.startup_obs import pool

    from scripts.startup.income import Income
    free = look("FPSSSHHH", ["A-3", "A-4", "A-5"], transports=("A-6",), needed=2)
    [lent] = decided(free)
    assert isinstance(lent.command, AddMembers) and lent.command.role == "transport"
    busy = look("FPSSSHHH", ["A-3", "A-4", "A-5"], transports=("A-6",), needed=2, income=Income(trade_rate=1.0))
    busy.running = [*busy.running, *observation(running=[pool("A-8")]).running]
    assert decided(busy) == []
