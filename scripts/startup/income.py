"""What contracts and trading earned, measured from the ledger (pure functions over `LedgerEntry`s), net per hour."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from scripts.startup.api import LedgerEntry
from scripts.startup.api.game import TradeRound
from scripts.startup.config import StartupConfig
from scripts.startup.contract_window import ContractWindow

HOUR = 3600.0


@dataclass
class Income:
    """What the choice between contracts and trading looks at (`choice.py`); every field None when unknown."""
    contract_rate: float | None = None  # net credits/h of the whole contracts inside the window
    contract_at: datetime | None = None  # when the latest of them was paid
    trade_rate: float | None = None  # measured net credits/h per ship of the trade pool
    trade_quote: float | None = None  # the planner's best route per hour for the command ship (not yet discounted)
    contract_window: ContractWindow = ContractWindow()  # the contract runs finished in the rolling profit window
    margin: int | None = None  # a contract's expected margin: the running plan's, else a cached open offer's


def contract_rate(entries: list[LedgerEntry], now: datetime,
                  cfg: StartupConfig) -> tuple[float | None, datetime | None]:
    """
    Net credits per hour of the contracts finished in the window: everything the contract plans (`contract_plan`
    actors, borrowed ships included) earned or spent, from the window's first such entry to the last payment of a
    contract that was paid twice (accepted and fulfilled). Purchases after that belong to the next contract, which has
    not paid yet, so they are left out. The span is at least `min_rate_span`. (None, None): no contract finished.
    """
    since = now - timedelta(seconds=cfg.choice_window)
    mine = sorted((e for e in entries if e.actor_kind == "contract_plan" and e.at >= since), key=lambda e: e.at)
    payments = Counter(e.good for e in mine if e.kind == "CONTRACT")
    done = [e.at for e in mine if e.kind == "CONTRACT" and payments[e.good] >= 2]
    if not done:
        return None, None
    end = max(done)
    span = max((end - mine[0].at).total_seconds(), cfg.min_rate_span)
    return sum(e.amount for e in mine if e.at <= end) / span * HOUR, end


def trade_rate(rounds: list[TradeRound], now: datetime, cfg: StartupConfig) -> float | None:
    """
    Net credits per hour per ship from the pool's completed trade rounds (never the ledger's cash: goods bought and
    not yet sold are no loss): each ship's rounds in the window over the time since its first one started, summed over
    the ships. None until the ships have together traded `min_rate_span` seconds.
    """
    since = now - timedelta(seconds=cfg.choice_window)
    done = [r for r in rounds if r.ship and r.finished_at is not None and r.finished_at >= since]
    first: dict[str, datetime] = {}
    for r in done:
        first[r.ship] = max(since, min(r.started_at, first.get(r.ship, r.started_at)))
    seconds = sum((now - at).total_seconds() for at in first.values())
    if seconds < cfg.min_rate_span:
        return None
    return sum(r.actual or 0 for r in done) / seconds * HOUR


def offer_margin(contract: Any, reader: Any, system: str | None) -> int | None:
    """An open contract's margin from cached prices: its payments less every unit still to deliver at the cheapest
    known price (fuel not counted, as `expected_margin` rough-counts it); None when a good has no known price."""
    cost = 0
    for term in contract.terms.deliver or []:
        prices = reader.cheapest(term.tradeSymbol, system)
        if not prices:
            return None
        cost += (term.unitsRequired - term.unitsFulfilled) * prices[0].purchase_price
    return contract.terms.payment.onAccepted + contract.terms.payment.onFulfilled - cost
