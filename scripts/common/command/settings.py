"""The thresholds of the command ship's choice (a base of each script's config)."""
from dataclasses import dataclass

from scripts.common.earning.settings import EarnSettings


@dataclass(frozen=True)
class CommandSettings(EarnSettings):
    choice_window: float = 7200.0  # seconds of ledger the measured rates look back over (live contracts: ~15 min each)
    # The command ship runs contracts until the completed runs of this rolling window lose money (window.py).
    contract_window: float = 18_000.0  # seconds (5 h) of finished contract runs the profit test sums
    contract_dwell: float = 1800.0  # a choice holds at least this long (no flapping when one run ages out)
    contract_borrow: int = 0  # pool ships a contract may borrow as buyers: they earn more trading
    route_trade: bool = True  # contract hauler, feeders, gate buyers and transports trade along their trips
