"""
The opportunity log: every opportunity we materialize (a trade round, a contract, a supply_market run, an
extraction operation, a gate build, a ship purchase) with what was expected of it and what it made.

    note_outcome(cache, "contract:C1", kind="contract", operation_id="a1", at=now, expected=1200, source="planner")
    close_outcome(cache, "contract:C1", at=later, status="done")      # actual = the ledger's net for the operation
    cache.reader.outcomes(kind="trade", since=t0)                      # rows (open ones with their actual so far)
    cache.reader.outcome_summary(rows)                                 # per kind: count, expected, actual, error %

The expected value is written where the decision is made (the trade round's plan, the operation's start; actors/
outcomes/ keeps the operations' estimates fresh), the actual when it finishes: the sum of the ledger rows made for
its `operation_id` (runtime/ledger.py) in its time window (and for its ship, for a one-ship round). Every write is
idempotent by `key` and takes a cache that has the methods (duck-typed, like runtime/writeback.py).
"""
from runtime.outcomes.query import OutcomeView, Summary, summarize
from runtime.outcomes.store import close_outcome, ledger_net, note_outcome

__all__ = ["OutcomeView", "Summary", "close_outcome", "ledger_net", "note_outcome", "summarize"]
