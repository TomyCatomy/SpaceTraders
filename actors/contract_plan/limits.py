"""What a contract's buyers pay per unit at most: the contract's payment shared over its bought goods.

Without a `max_unit_price`, a buyer stops above `stop_above` = the good's known price (at its seller, when the plan
was made) times payment / cost, where payment is the contract's onAccepted + onFulfilled and cost is every bought
unit it requires at those known prices; the factor is at least 1. So buying never costs more than the contract pays
(were every bought good to climb by the same factor), and a contract that pays less than its goods cost at the known
prices still buys at those prices, but not above. FulfillContract then sends no more buyers than can buy under the
limit (actors/contract/impact.py). Without a known price for every bought good, or the payment, there is no limit.
"""
import math

from actors.contract_plan.state import ContractPlanState


def unit_limits(s: ContractPlanState) -> dict[str, int]:
    """good -> its buyers' `stop_above`, for every bought good; empty if a price or the payment is unknown."""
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
