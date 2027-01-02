"""The command ship's contract rule."""
from scripts.common.api import Do, Match, Rule, Start


def contract_rule(rule_id: str, borrow: int, route_trade: bool, match: Match | None = None) -> Rule:
    """No reserve: the contract's goods are the budget's first claim, and the trading budget holds what trading and
    contracts seed growth with. It borrows `borrow` pool ships (0: they earn more trading)."""
    params = {"borrow": borrow, **({"route_trade": True} if route_trade else {})}
    return Rule(id=rule_id, match=match or Match(roles=["COMMAND"]),
                do=Do(start=Start(kind="contract", params=params)))
