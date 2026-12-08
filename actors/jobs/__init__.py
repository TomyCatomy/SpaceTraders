"""
Job kinds: what the dispatcher (actors/dispatcher.py) may start for an idle ship.

A job kind is a name and a factory. The factory gets the ship as the dispatcher last saw it (`ShipInfo`) and the
parameters of the policy rule that chose the job, and returns the state of a new top-level actor for that ship, or
None to decline (nothing to do for this ship right now; the dispatcher then tries the next matching rule):

    def make_mine(ship: ShipInfo, params: dict[str, Any]) -> BaseState | None:
        return MineState(ship=ship.symbol, ...)

    JOBS.register("mine", make_mine, "extract ore")

Register at import time of the module that defines the actor, and import that module before the dispatcher runs (as
for state kinds). The returned state must claim the ship (`ship_lease(ship.symbol)` in its `tree_claims()`): the
lease is how the dispatcher knows the ship is busy; a state that does not claim it is not started.

Factories are pure and quick (no API calls, no awaits): they run inside a dispatcher step. A factory should decline
when there is nothing to do, rather than return a job that finishes at once, because a finished job frees the ship
and wakes the dispatcher, which would ask again.

A factory that needs more than the ship to decide (e.g. cached market prices) registers with `wants_context=True`
and is then called with a third argument, a `JobContext` (the dispatcher's clock time, the context's cache, with
its `CacheReader` as `reader` when it has one, and the current leases). Two-argument factories are called as before.
The `trade` job (actors/trade.py) is one:

    def trade_job(ship: ShipInfo, params: dict[str, Any], context: JobContext) -> TradeState | None:
        if context.reader is None: return None   # nothing to plan from
        ...

    JOBS.register("trade", trade_job, "...", wants_context=True)

`JobContext` also carries `idle_ships` (every ship the dispatcher considers idle now, this one included) and
`running()` (live states of the running top-level actors), for jobs that split work among ships without a shared
parent; the `scout` job (actors/scout.py) uses both.
"""
from actors.jobs.context import JobContext, ShipInfo
from actors.jobs.registry import JOBS, Job, JobRegistry
from actors.jobs.station_job import station

__all__ = [
    "JOBS", "Job", "JobContext", "JobRegistry", "ShipInfo", "station",
]
