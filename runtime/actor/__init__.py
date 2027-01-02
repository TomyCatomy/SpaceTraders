"""
Actors are state machines: a state class plus a table of step functions, one per phase.

A step takes the state and a context, does one thing (normally one API call), and returns what happens next:
- a phase: continue there;
- `Call(child_state, then=phase)`: run a sub-actor to completion, then continue at `then`;
- `Spawn([child_state, ...], then=phase)`: start the children as separate top-level actors running in parallel,
  wait for all of them, then continue at `then` (where `finished_children()` returns their final states);
- `Spawn([...], then=phase, wait="any")`: the same, but continue at `then` as soon as any child has finished (or
  `busy_until` has passed, or, if the step set `awaiting_nudge`, a `Supervisor.nudge` arrived), with
  `newly_finished_children()` giving the ones that finished (maybe none) and taking them; the others keep running.
  Finished children no step has taken (e.g. because it was resuming after a `Call`) stay until one does.
  That step may return another `Spawn` (its children join the running ones), a phase (wait again, then run it), or
  a `Call`; it may not finish the node while children still run;
- `None`: this actor is done.

The runner, not the actor, owns the loop. Each step runs on a deep copy of the state and is committed (and saved)
only if it returns normally, so a step that fails half way leaves no partial changes. Locals of a step die when it
returns, so everything that must survive lives on the state by construction.
"""
from runtime.actor.context import Call, Outcome, Spawn, StepContext
from runtime.actor.current import current_actor
from runtime.actor.registry import Actor, actor_for
from runtime.actor.runner import ActorRunner
from runtime.actor.waits import Change

__all__ = [
    "Actor", "ActorRunner", "Call", "Change", "Outcome", "Spawn", "StepContext", "actor_for", "current_actor",
]
