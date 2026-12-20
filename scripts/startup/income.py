"""What contracts and trading earned, measured from the ledger (pure functions over `LedgerEntry`s), net per hour."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from runtime.cache.reader_ledger import LedgerEntry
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


def trade_rate(entries: list[LedgerEntry], pool: str, now: datetime, cfg: StartupConfig) -> float | None:
    """
    Net credits per hour per ship of the trade pool `pool`: each ship's net from its first entry in the window to now,
    over its hours, summed over the ships. None until the ships have together traded `min_rate_span` seconds.
    """
    since = now - timedelta(seconds=cfg.choice_window)
    by_ship: dict[str, list[LedgerEntry]] = {}
    for entry in entries:
        if entry.actor_id == pool and entry.ship and entry.kind in ("PURCHASE", "SELL") and entry.at >= since:
            by_ship.setdefault(entry.ship, []).append(entry)
    seconds = sum((now - min(e.at for e in es)).total_seconds() for es in by_ship.values())
    if seconds < cfg.min_rate_span:
        return None
    return sum(e.amount for es in by_ship.values() for e in es) / seconds * HOUR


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
