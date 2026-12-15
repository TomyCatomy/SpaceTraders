"""
The dispatcher: keeps the agent's ships busy according to a policy, and is the control point for front ends.

Two parts:

- `DispatcherState` / `DispatcherActor`: a persistent top-level actor, so its policy and what it has assigned
  survive restarts and every API call it makes follows the actor rules (crash replay, step lint). It loops:
  SCAN (`Call` FetchShips) -> PLAN (settle finished jobs, pick one idle ship and build its job) -> START (start that
  job as a top-level actor) -> PLAN ... until no idle ship gets a job; then it parks in SCAN with `awaiting_nudge`
  until something frees a ship (any actor that held a lease finishes), the policy changes, or `rescan_seconds`
  passes. It never busy-polls.
- `Dispatcher`: the long-running domain object a front end holds (`DispatcherControl`, runtime/control.py). It owns
  no loop of its own: it starts or finds the dispatcher actor, turns finish events into nudges, and carries out
  commands through the Supervisor. It knows nothing about who calls it.

An idle ship is one no actor holds a lease on (paused actors keep theirs), that is not `reserved` by the policy,
not `held` (its dispatcher job was cancelled, or a manual command took it out of a pool or held it) and not backing
off after its jobs failed.

Manual allocation (`allocation.py`, `holds.py`, `manual.py`, `pool_views.py`): the `Dispatcher` carries out the
allocation commands of runtime/control/allocation.py over `MultiShipControl` (actors/multi_ship), and shows pools
with their ships and candidates (`pools()`, `pool(id)`). Policy rules are tried in
order; the first whose filters match and whose job factory returns a state wins (actors/jobs.py). `AssignJob` with
`replace` (`replace.py`, `replaceable.py`) cancels the single-ship actor holding the ship and starts the job, the ship
held meanwhile (`replacements`, completed again after a restart).

Events (runtime/events.py): besides the usual actor events, it publishes `dispatcher.job_started` when START starts a
job, `dispatcher.ship_backoff` when a job failed and the ship waits, and `dispatcher.ship_held` when a job was
cancelled. They are published from inside its steps, so they are informational (a discarded step may repeat one).

Crash safety: which ships are busy is never taken from the dispatcher's own state but from the leases, so a job
started just before a crash is seen as busy afterwards. A job is chosen in one step (PLAN: stored as `pending`) and
started in the next (START), which does not start it again if its row already exists; so no job is started twice.
"""
from actors.automation import JobRule
from actors.dispatcher.actor import DispatcherActor
from actors.dispatcher.dispatcher import Dispatcher
from actors.dispatcher.policy import Assignment, DispatcherPhase, DispatcherPolicy, DispatcherState
from actors.dispatcher.ship_states import STATES as SHIP_STATES

__all__ = [
    "Assignment", "Dispatcher", "DispatcherActor", "DispatcherPhase", "DispatcherPolicy", "DispatcherState",
    "JobRule", "SHIP_STATES",
]
