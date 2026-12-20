"""The contract side of the command ship's choice: the net of the contract runs that FINISHED in a rolling window."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from scripts.startup.config import StartupConfig


@dataclass(frozen=True)
class ContractWindow:
    runs: int = 0  # completed contract runs that finished inside the window
    net: int = 0  # their payments less their goods and fuel (the outcome rows' ledger actual), summed


def window_of(rows: list[Any], now: datetime, cfg: StartupConfig) -> ContractWindow:
    """
    Sum the opportunity log's `contract` rows (`OutcomeView`; actual = the ledger's net by operation id, fixed when
    the run ended) that ended `done` within `cfg.contract_window` seconds. A running, failed or stopped run counts
    for nothing: neither its revenue nor its expenses.
    """
    since = now - timedelta(seconds=cfg.contract_window)
    done = [r for r in rows if r.kind == "contract" and r.status == "done" and r.actual is not None
            and r.finished_at is not None and since <= r.finished_at <= now]
    return ContractWindow(len(done), sum(r.actual for r in done))


def read_window(reader: Any, now: datetime, cfg: StartupConfig) -> ContractWindow:
    return window_of(reader.outcomes(now, kind="contract", limit=None), now, cfg)


def losing(window: ContractWindow) -> bool:
    """Contracts lose money: at least one completed run in the window and a negative net."""
    return window.runs > 0 and window.net < 0
