"""How a contract ranks in a budget: its return on the goods' cost (a route may boost it)."""
from actors.contract_plan.state import ContractPlanState


def contract_score(s: ContractPlanState) -> float:
    """(onAccepted + onFulfilled - cost) / cost, over every unit the contract asks for, at the sellers' known
    prices. 0 while a price is unknown."""
    cost = 0
    for term in s.deliveries:
        source = s.sellers.get(term.tradeSymbol)
        if source is None:  # mined or diverted: nothing to pay
            continue
        price = s.prices_seen.get(source, {}).get(term.tradeSymbol)
        if price is None:
            return 0.0
        cost += term.unitsRequired * price
    return 0.0 if cost == 0 else (s.on_accepted + s.on_fulfilled - cost) / cost
