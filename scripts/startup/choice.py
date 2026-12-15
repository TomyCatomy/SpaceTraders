"""Contracts or trading for the command ship: a pure rule over the measured rates (`Income`) and the choice so far."""
from dataclasses import dataclass

from scripts.startup.config import StartupConfig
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
    What the command ship does next, from the net credits per hour of contracts (the finished contracts in the
    ledger window, else the last measured rate kept in the Progress) against trading's (`trading_rate`):
    1. A contract's expected margin (the running plan's, else a cached open offer's) above what trading earns in
       `contract_hours` takes the contract.
    2. In contract mode it stays until a contract has finished since it began (the measurement; at most
       `choice_window` seconds), then leaves only when trading is `switch_ratio` times ahead. A quoted trading rate
       never takes the ship from measured contracts: only measured trading does (a quote decides only while
       contracts are unmeasured too).
    3. In trade mode it stays until contracts were `switch_ratio` times ahead (kept rate), or `contract_retry` seconds
       passed since they were measured: then one contract is tried again.
    """
    trade, source = trading_rate(obs, cfg)
    rate = obs.income.contract_rate if obs.income.contract_rate is not None else progress.contract_rate
    numbers = f"contracts {_rate(rate)}/h, trading {trade:,.0f}/h ({source})"
    margin = obs.income.margin
    if margin is not None and margin > 0 and margin > trade * cfg.contract_hours:
        return Choice(CONTRACT, f"a contract's margin {margin:,} beats trading {trade:,.0f}/h x {cfg.contract_hours} h")
    since = progress.command_mode_at or obs.now
    if progress.command_mode == CONTRACT:
        return _in_contracts(obs, cfg, rate, trade, source, numbers, since)
    if rate is not None and rate > trade * cfg.switch_ratio:
        return Choice(CONTRACT, f"contracts are ahead: {numbers}")
    measured = progress.contract_rate_at or since
    if (obs.now - measured).total_seconds() >= cfg.contract_retry:
        return Choice(CONTRACT, f"trying a contract again after {cfg.contract_retry:.0f} s: {numbers}")
    return Choice(TRADE, f"trading is ahead: {numbers}")


def _in_contracts(obs: Observation, cfg: StartupConfig, rate: float | None, trade: float, source: str,
                  numbers: str, since) -> Choice:
    finished = obs.income.contract_at is not None and obs.income.contract_at >= since
    if not finished and (obs.now - since).total_seconds() < cfg.choice_window:
        return Choice(CONTRACT, f"measuring contracts: none finished yet ({numbers})")
    if rate is not None and source == "quoted":
        return Choice(CONTRACT, f"contracts are measured, trading is only quoted: {numbers}")
    if rate is None or trade > rate * cfg.switch_ratio:
        return Choice(TRADE, f"trading is ahead: {numbers}")
    return Choice(CONTRACT, f"contracts are ahead: {numbers}")


def _rate(rate: float | None) -> str:
    return "unknown" if rate is None else f"{rate:,.0f}"
