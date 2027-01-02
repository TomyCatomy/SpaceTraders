"""What the startup run's observation gives the command ship's choice (`scripts/common/command/`)."""
from scripts.common.command import CONTRACT, TRADE, Choice, quoted_rate
from scripts.common.command import choose_mode as _choose
from scripts.startup.config import StartupConfig
from scripts.startup.observe import Observation
from scripts.startup.progress import Progress

__all__ = ["CONTRACT", "TRADE", "Choice", "choose_mode", "trading_rate"]


def trading_rate(obs: Observation, cfg: StartupConfig) -> tuple[float, str]:
    """Net credits/h a ship earns trading: the pool's measured rate per ship, until it has one the planner's best
    route for the command ship's hold, discounted and capped (`quoted_rate`; 0 when no route is known)."""
    if obs.income.trade_rate is not None:
        return obs.income.trade_rate, "measured"
    return quoted_rate(obs.income.trade_quote or 0.0, cfg), "quoted"


def choose_mode(obs: Observation, progress: Progress, cfg: StartupConfig) -> Choice:
    rate, source = trading_rate(obs, cfg)
    frozen = ", tainted: the markets looked frozen" if progress.frozen else ""
    return _choose(obs.income.contract_window, f"{rate:,.0f}/h ({source}{frozen})", progress.command_mode,
                   progress.command_mode_at or obs.now, obs.now, cfg)
