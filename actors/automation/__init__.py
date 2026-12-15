"""
Automation (design: docs/design/operations.md, section 5 and "Step 7 as built"): rules and targets.

- `rules.py`: the `Rule` (`match` the idle ship, `do` one of `join` / `start` / `hold`, `limits`); a policy keeps
  the rules in order; the first that does not decline wins.
- `targets.py`: a `Target` per operation (ships, per-role counts, optionally `buy` with its required `credit_reserve`)
  and the pure shortfall arithmetic. The dispatcher fills a shortfall from idle ships first, then by one purchase.

The dispatcher applies both (actors/dispatcher/choose.py, fill.py); HQ edits them under `/automation` and
`PATCH /operations/{id}`.
"""
from actors.automation.rules import Do, Join, Limits, Match, Rule, Start
from actors.automation.targets import Target, TargetBuy, TargetSpec, counts, shortfalls, view

__all__ = [
    "Do", "Join", "Limits", "Match", "Rule", "Start", "Target", "TargetBuy", "TargetSpec", "counts",
    "shortfalls", "view",
]
