"""Contracts or trading for the command ship: contracts until the finished runs of a rolling window lose money."""
from dataclasses import dataclass

from scripts.startup.config import StartupConfig
from scripts.startup.contract_window import losing
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

CONTRACT, TRADE = "contract", "trade"


@dataclass(frozen=True)
class Choice:
    mode: str  # CONTRACT or TRADE
    text: str  # why, with the numbers


def trading_rate(obs: Observation, cfg: StartupConfig) -> tuple[float, str]:
    """Net credits/h a ship earns trading: the pool's measured rate per ship, until it has one the planner's best
    route for the command ship's hold discounted by `trade_quote_factor` (the best route is the fresh one: it wears
    down as our own trades move the prices; 0 when no route is known) and capped at `trade_quote_cap`."""
    if obs.income.trade_rate is not None:
        return obs.income.trade_rate, "measured"
    return min((obs.income.trade_quote or 0.0) * cfg.trade_quote_factor, cfg.trade_quote_cap), "quoted"


def choose_mode(obs: Observation, progress: Progress, cfg: StartupConfig) -> Choice:
    """
    What the command ship does next. Contracts run until they lose money: the net of the contract runs that finished
    in the last `contract_window` seconds (`contract_window.py`; unfinished runs count for nothing) is negative.
    Then the ship trades; the window slides, the losing runs age out and the ship returns to contracts (a window with
    no completed run, or a net >= 0, means contracts). No price guard, no comparison with trading's rate (that only
    goes into the log). A choice holds for at least `contract_dwell` seconds after the last change.
    """
    trade, source = trading_rate(obs, cfg)
    window = obs.income.contract_window
    numbers = (f"contracts: {window.runs} completed runs in the last {cfg.contract_window / 3600:g} h, "
               f"net {window.net:,}; trading {trade:,.0f}/h ({source}"
               f"{', tainted: the markets looked frozen' if progress.frozen else ''})")
    mode = progress.command_mode
    since = progress.command_mode_at or obs.now
    if (obs.now - since).total_seconds() < cfg.contract_dwell:
        return Choice(mode, f"holding {mode} for {cfg.contract_dwell:.0f} s after the last change: {numbers}")
    if losing(window):
        return Choice(TRADE, f"contracts lose money: {numbers}")
    if mode == TRADE:
        return Choice(CONTRACT, f"contracts no longer lose money over the window: {numbers}")
    return Choice(CONTRACT, f"contracts do not lose money: {numbers}")
