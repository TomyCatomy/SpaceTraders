"""What a step's outcome does to its node: a sub-actor called, children spawned, a new phase, or done."""
from dataclasses import dataclass, field

from runtime.actor.context import Call, Outcome, Spawn, StepContext
from runtime.actor.registry import _ACTORS
from runtime.state import BaseState, Status


class SpawnError(Exception):
    """A Spawn that can never work (no supervisor, or a child kind without an actor). Fails the node at once."""


@dataclass
class Attempt:
    """A step that ran: its outcome, and what the node was resuming from when it ran."""
    outcome: Outcome = None
    consumed_sub: bool = False  # resuming after a finished Call
    consumed_children: bool = False  # resuming after a Spawn
    still_running: list[str] = field(default_factory=list)  # children not finished when the step ran


def check_outcome(attempt: Attempt, ctx: StepContext) -> None:
    if isinstance(attempt.outcome, Spawn):
        _check_spawn(attempt.outcome, ctx)
    if attempt.still_running and attempt.outcome is None:
        raise SpawnError(f"cannot finish while {len(attempt.still_running)} spawned actor(s) still run")


def _check_spawn(spawn: Spawn, ctx: StepContext) -> None:
    if ctx.supervisor is None:
        raise SpawnError("Spawn needs a Supervisor (StepContext.supervisor is not set)")
    if spawn.wait not in ("all", "any"):
        raise SpawnError(f"Spawn.wait must be 'all' or 'any', not {spawn.wait!r}")
    if not spawn.children:
        raise SpawnError("Spawn needs at least one child")
    for child in spawn.children:
        if child.kind not in _ACTORS:
            raise SpawnError(f"no actor registered for spawned state kind {child.kind!r}")


def apply_outcome(node: BaseState, actor_id: str, attempt: Attempt) -> None:
    """Record a successful step on its node: what it consumed, then where its outcome leads."""
    if attempt.consumed_sub:
        node.sub, node.resume = None, None
    if attempt.consumed_children:
        if not node.wait_any:  # all were waited for; after a wait for any, only those the step took have left
            node.children = attempt.still_running
        node.spawned = []
    node.failures, node.last_error, node.error_code, node.outages = 0, None, None, 0
    _follow(node, actor_id, attempt.outcome)
    node.wait_any = node.wait_any and bool(node.children)


def _follow(node: BaseState, actor_id: str, outcome: Outcome) -> None:
    if isinstance(outcome, Call):
        node.sub, node.resume = outcome.child, outcome.then.value
    elif isinstance(outcome, Spawn):
        _add_children(node, actor_id, outcome)
    elif outcome is None:
        node.status = Status.DONE
    else:
        node.phase = outcome


def _add_children(node: BaseState, actor_id: str, spawn: Spawn) -> None:
    for child in spawn.children:
        child.parent_id = actor_id
    node.children = [*node.children, *(child.actor_id for child in spawn.children)]
    node.wait_any = spawn.wait == "any"
    node.phase = spawn.then


def hand_back(path: list[BaseState]) -> None:
    """If the deepest node just finished and was called by a parent, the parent continues at its resume phase."""
    node = path[-1]
    if node.finished and len(path) > 1:
        parent = path[-2]
        parent.phase = parent.phase_type()(parent.resume)
