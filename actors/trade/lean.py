"""Lean rounds: with little cash, trade with what there is so it compounds back.

Below `lean_margin` credits a round's `min_profit` is scaled to the cash: at most 1/LEAN_PROFIT_DIVISOR of the
credits (at least 1), so small rounds count. Above it nothing changes. `lean_margin` None switches it off. Only the
profit asked for changes, never a loss: a plan still has to earn its (scaled) `min_profit`.
"""
LEAN_MARGIN = 20_000  # credits under which rounds are lean (about one round's working cash)
LEAN_PROFIT_DIVISOR = 20  # lean rounds ask for a profit of credits / 20 (5 % of the cash), at most `min_profit`


def lean_profit(credits: int | None, min_profit: int, margin: int | None) -> int:
    """The `min_profit` a round plans with, given the credits it has (unknown credits: as configured)."""
    if margin is None or credits is None or credits >= margin:
        return min_profit
    return min(min_profit, max(1, credits // LEAN_PROFIT_DIVISOR))


def min_profit_of(s) -> int:
    """`lean_profit` of a TradeState."""
    return lean_profit(s.spendable, s.min_profit, s.lean_margin)
