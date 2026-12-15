"""Fixtures for every test."""
import pytest

import actors.contract.state as contract_state
import actors.trade.state as trade_state
import harness.sampling as sampling


@pytest.fixture(autouse=True)
def forget_process_memory():
    """Some actors remember things for the whole process (ships that found no trade, contracts found infeasible):
    every test starts and ends without them."""
    trade_state._IDLE.clear()
    contract_state._INFEASIBLE.clear()
    yield
    trade_state._IDLE.clear()
    contract_state._INFEASIBLE.clear()


def pytest_addoption(parser):
    parser.addoption("--crash-full", action="store_true",
                     help="crash-replay tests crash at every request (default: an even sample of at most 8 per mode)")


def pytest_configure(config):
    if config.getoption("--crash-full"):
        sampling.settings["full"] = True
