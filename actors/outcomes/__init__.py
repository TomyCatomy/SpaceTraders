"""
The opportunity log's writers outside the actors' steps (runtime/outcomes/ holds the table and its reads).

    OutcomeLogger(supervisor).start()    # the dispatcher starts it

- `estimate.py`: what a contract (the profit check's margin), a supply_market run (its loss cap), a gate build (its
  budgeted spend) and an extraction operation (its sites' credits per hour, measured or modelled) expect.
- `logger.py`: `OutcomeLogger`, following the supervisor's events: opens `op:<id>` when an operation is first seen,
  refines the estimate while it runs (every 10 minutes at most), closes it when the operation ends (its actual is
  the ledger's net for the operation id); on start it closes the rows whose operation ended unseen.
- `purchases.py`: `PurchaseLog`: each ship bought is a row `purchase:<ship>`, expected = the score's rate x a 6 hour
  window - price, actual = what the ship made under any operation in the window - price, closed after it.
Trade rounds are logged by the trade steps themselves (`actors/trade/history.py`), which know the plan.
"""
from actors.outcomes.estimate import Estimate, estimate
from actors.outcomes.logger import OutcomeLogger

__all__ = ["Estimate", "OutcomeLogger", "estimate"]
