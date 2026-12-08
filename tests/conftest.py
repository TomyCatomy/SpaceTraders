"""Fixtures for every test."""
import pytest

import actors.contract.state as contract_state
import actors.trade.state as trade_state


@pytest.fixture(autouse=True)
def forget_process_memory():
    """Some actors remember things for the whole process (ships that found no trade, contracts found infeasible):
    every test starts and ends without them."""
    trade_state._IDLE.clear()
    contract_state._INFEASIBLE.clear()
    yield
    trade_state._IDLE.clear()
    contract_state._INFEASIBLE.clear()
