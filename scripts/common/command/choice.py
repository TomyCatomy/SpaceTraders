"""Contracts or trading for the command ship: contracts until the finished runs of a rolling window lose money."""
from dataclasses import dataclass
from datetime import datetime

from scripts.common.command.settings import CommandSettings
from scripts.common.command.window import ContractWindow, losing

CONTRACT, TRADE = "contract", "trade"


@dataclass(frozen=True)
class Choice:
    mode: str  # CONTRACT or TRADE
    text: str  # why, with the numbers


def choose_mode(window: ContractWindow, trading: str, mode: str, since: datetime | None, now: datetime,
                cfg: CommandSettings) -> Choice:
    """
    What the command ship does next. Contracts run until they lose money: the net of the contract runs that finished
    in the last `contract_window` seconds (`window.py`; unfinished runs count for nothing) is negative.
    Then the ship trades; the window slides, the losing runs age out and the ship returns to contracts (a window with
    no completed run, or a net >= 0, means contracts). No price guard, no comparison with trading's rate (`trading`
    only goes into the log). A choice holds for at least `contract_dwell` seconds after `since`, the last change
    (None: nothing to hold).
    """
    numbers = (f"contracts: {window.runs} completed runs in the last {cfg.contract_window / 3600:g} h, "
               f"net {window.net:,}; trading {trading}")
    if since is not None and (now - since).total_seconds() < cfg.contract_dwell:
        return Choice(mode, f"holding {mode} for {cfg.contract_dwell:.0f} s after the last change: {numbers}")
    if losing(window):
        return Choice(TRADE, f"contracts lose money: {numbers}")
    if mode == TRADE:
        return Choice(CONTRACT, f"contracts no longer lose money over the window: {numbers}")
    return Choice(CONTRACT, f"contracts do not lose money: {numbers}")
