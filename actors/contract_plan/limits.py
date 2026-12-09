"""The price a contract's buyers are paced by: the contract's payment shared over its bought goods.

The limit is the good's known price (at its seller, when the plan was made) times payment / cost, where payment is
the contract's onAccepted + onFulfilled and cost is every bought unit it requires at those known prices; the factor
is at least 1. Without a known price for every bought good, or the payment, there is no limit.

By default it is soft (`DirectTradeSupplierState.pace_above`): the buyers never stop on price and FulfillContract holds
no units back for it (actors/contract/impact.py): the good gets every batch it needs, at full speed, whatever the price;
the buyers still take turns at the market and re-read the price per lot. An accepted contract never stalls on price: the
contract pipeline is worth far more than one contract's loss (live, a 2 % margin IRON contract sat 3 hours when its
price climbed past a hard limit).
An explicit `max_unit_price` replaces it: the one, hard, limit, by which batches are sized and above which buyers
stop (live, a min of both kept a 330 limit stuck at the 276 known price, `after 0 more units`).
"""
import math

from actors.contract_plan.state import ContractPlanState


def unit_limits(s: ContractPlanState) -> dict[str, int]:
    """good -> its buyers' pacing limit, for every bought good; empty if a price or the payment is unknown."""
    required: dict[str, int] = {}
    for term in s.deliveries:
        if term.tradeSymbol in s.sellers and term.tradeSymbol not in s.mines:
            required[term.tradeSymbol] = required.get(term.tradeSymbol, 0) + term.unitsRequired
    prices = {good: s.prices_seen.get(s.sellers[good], {}).get(good) for good in required}
    if not required or s.on_fulfilled <= 0 or any(not price for price in prices.values()):
        return {}
    cost = sum(units * prices[good] for good, units in required.items())
    factor = max(1.0, (s.on_accepted + s.on_fulfilled) / cost)
    return {good: math.floor(prices[good] * factor) for good in required}
