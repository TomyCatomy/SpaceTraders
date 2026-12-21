"""Lean rounds: when cash runs short, trade with what there is so it compounds back.

A trade pool's `credit_reserve` keeps cash for the contracts, ships and the gate. When the credits fall to
`credit_reserve + lean_margin` (a contract's buyers stop at their floor, the same reserve) that cash is not a reserve
any more but all there is, and a pool that kept it idle would leave a part-bought contract unfunded for good
(live: 1.5k credits, reserve 40k, `no trade route clears 500`). Such a round is lean:
- the reserve is not kept (the round spends what it has; the cash comes back with the sale),
- `min_profit` is scaled to the cash: at most 1/LEAN_PROFIT_DIVISOR of the credits (at least 1), so small rounds count.
Above the margin nothing changes. `lean_margin` None switches it off. Only the cash changes, never a loss: a plan
still has to earn its (scaled) `min_profit`.
"""
LEAN_MARGIN = 20_000  # credits above the reserve under which rounds are lean (about one round's working cash)
LEAN_PROFIT_DIVISOR = 20  # lean rounds ask for a profit of credits / 20 (5 % of the cash), at most `min_profit`


def lean_terms(credits: int | None, reserve: int, min_profit: int, margin: int | None) -> tuple[int, int]:
    """(reserve, min_profit) a round plans with, given the credits it has (unknown credits: as configured)."""
    if margin is None or credits is None or credits >= reserve + margin:
        return reserve, min_profit
    return 0, min(min_profit, max(1, credits // LEAN_PROFIT_DIVISOR))


def terms(s) -> tuple[int, int]:
    """`lean_terms` of a TradeState."""
    return lean_terms(s.spendable, s.credit_reserve, s.min_profit, s.lean_margin)
