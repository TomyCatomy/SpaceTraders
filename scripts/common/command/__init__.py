"""
The command ship's choice between contracts and trading, shared by the scripts: the thresholds (`settings`), what the
contracts and the pool earned (`window`, `rates`), the choice (`choice`), and what carries it out (`moves`: into and
out of the trade pool; `rules`: the contract rule).
"""
from scripts.common.command.choice import CONTRACT, TRADE, Choice, choose_mode
from scripts.common.command.moves import join_pool, leave_pool
from scripts.common.command.rates import quoted_rate, trade_rate
from scripts.common.command.rules import contract_rule
from scripts.common.command.settings import CommandSettings
from scripts.common.command.window import ContractWindow, losing, window_of

__all__ = ["CONTRACT", "TRADE", "Choice", "CommandSettings", "ContractWindow", "choose_mode", "contract_rule",
           "join_pool", "leave_pool", "losing", "quoted_rate", "trade_rate", "window_of"]
