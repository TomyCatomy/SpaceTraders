"""A ship order the budget would refuse waits instead; the gate check names a cash shortfall; stop signals work."""
import signal
from types import SimpleNamespace as NS

import pytest
from support.startup import config
from support.startup_obs import observation, progress

from scripts.startup.__main__ import stop_on_signals
from scripts.startup.buying import purchase_wait
from scripts.startup.checks.observe_gate import _short_of_cash
from scripts.startup.progress import Phase


def test_a_ship_the_budget_holds_back_waits():
    obs = observation("FPHH", credits=300_000)
    cfg, run = config(), progress(Phase.FLEET)
    obs.ship_room = lambda reserve: 90_000
    waiting = purchase_wait(obs, run, cfg, "buy:X", "X", 100_000)
    assert "budget holds it back" in waiting.text
    obs.ship_room = lambda reserve: 250_000
    assert purchase_wait(obs, run, cfg, "buy:X", "X", 100_000) is None


def test_the_gate_check_blames_cash_before_price():
    build = NS(credit_reserve=151_850)
    assert "gate's reserve 151850" in _short_of_cash(150_900, build, 3746)
    assert _short_of_cash(400_000, build, 3746) is None


@pytest.fixture
def signals():
    kept = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM)}
    yield
    for number, handler in kept.items():
        signal.signal(number, handler)


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_interrupt_and_terminate_stop_a_run_started_with_interrupts_ignored(signals, number):
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    stop_on_signals()
    with pytest.raises(KeyboardInterrupt):
        signal.raise_signal(number)
