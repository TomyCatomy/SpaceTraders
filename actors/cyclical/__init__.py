"""
CyclicalActor: one cycle of a ship's work, from parts that are actors.

`CyclicalState` (kind `cyclical`) runs once and ends; its parent starts a new one for the next cycle, choosing with
the `prepare` flag (`Prepare`, default RESET) what runs first:
1. Prepare: INIT runs the `init` actor (the first cycle: get to where a cycle begins), RESET runs the `reset`
   actor (every later cycle: back to square one, e.g. the trip back to where the task's trip begins); TERMINATE runs
   the `terminate` actor and then ends at once, with no condition and no task. The parent picks TERMINATE when no
   more work will come: the ship need not get back to square one, but winds down (e.g. sells what is left, or waits
   somewhere useful for its next lease).
2. Wait for the start condition: `Call` the `start` actor (a `ConditionState`, DONE once the condition holds, with
   `fulfilled`). None: the condition is true at once (a source step with no prerequisites).
3. Run the `task` actor.
Any part may be None, and is then skipped. A condition that ends unfulfilled (or a stop asked with `request_stop`, a
`Supervisor.update` change, which also ends a waiting condition at once) ends the cycle without its task. Every part
is a template: a copy is `Call`ed with the cyclical actor's `ship` filled in (`with_ship`). To run several actors as
one part, make the part a SequenceActor (actors/sequence.py); this actor does not know what its parts are.

Its parts not run yet are its `pending_parts()` and the finished ones are kept in `results` (`done_parts()`), so the
generic helpers of runtime/parts.py reach them: changes for parts not started yet, and accounting afterwards.

Crash safety: each part keeps its own; this actor only records finished parts, saved with the step that consumes the
part. A part interrupted by a crash resumes inside its own state.
"""
from actors.cyclical.actor import CyclicalActor, request_stop
from actors.cyclical.state import ConditionState, CyclicalState, Prepare

__all__ = [
    "ConditionState", "CyclicalActor", "CyclicalState", "Prepare", "request_stop",
]
