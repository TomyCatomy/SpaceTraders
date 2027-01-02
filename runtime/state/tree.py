"""Working with a state's tree: finished sub-actors and children, cancelling, loading from JSON."""
from runtime.state.base import BaseState, S, Status


def cancel_tree(state: BaseState) -> None:
    """Mark every unfinished node of a top-level state CANCELLED (no-op on a finished state)."""
    if state.finished:
        return
    for node in state.walk():
        if not node.finished:
            node.status = Status.CANCELLED
            node.last_error = "cancelled"
            node.busy_until = None
            node.awaiting_nudge = False
    state.paused = False


class ChildFailed(Exception):
    """
    A called sub-actor (or spawned child) ended FAILED or CANCELLED. Raised by `finished_sub` and
    `finished_children`; fails the parent's step without retrying.
    """


def finished_sub(state: BaseState, expected: type[S], allow_failed: bool = False) -> S:
    """The finished sub-actor of `state`, typed. Use it in the step a `Call` resumes at."""
    sub = state.sub
    if not isinstance(sub, expected) or not sub.finished:
        raise TypeError(f"expected a finished {expected.__name__} sub-actor, found {type(sub).__name__}")
    if sub.status is not Status.DONE and not allow_failed:
        raise ChildFailed(f"{sub.kind} {sub.status.lower()}: {sub.last_error}")
    return sub


def finished_children(state: BaseState, expected: type[S], allow_failed: bool = False) -> list[S]:
    """The final states of the actors `state` spawned, in spawn order. Use it in the step a `Spawn` continues at."""
    children = state.spawned
    if not children or not all(isinstance(c, expected) and c.finished for c in children):
        raise TypeError(f"expected finished {expected.__name__} children, found {[type(c).__name__ for c in children]}")
    failed = [c for c in children if c.status is not Status.DONE]  # FAILED or CANCELLED
    if failed and not allow_failed:
        raise ChildFailed("; ".join(f"{c.kind} {c.actor_id} {c.status.lower()}: {c.last_error}" for c in failed))
    return children


def newly_finished_children(state: BaseState, expected: type[S], allow_failed: bool = False) -> list[S]:
    """
    For a node waiting with `Spawn(..., wait="any")`: the children that finished since its last step, in spawn order
    (empty when it woke because `busy_until` passed). Calling it takes them: their ids leave `children` when this step
    commits. A step that does not call it (e.g. one resuming after a `Call`) leaves them for a later step to get. The
    others keep running and are waited for again. Raises ChildFailed for a FAILED or CANCELLED one unless
    `allow_failed`.
    """
    children = state.spawned
    if not all(isinstance(c, expected) and c.finished for c in children):
        raise TypeError(f"expected finished {expected.__name__} children, found {[type(c).__name__ for c in children]}")
    failed = [c for c in children if c.status is not Status.DONE]
    if failed and not allow_failed:
        raise ChildFailed("; ".join(f"{c.kind} {c.actor_id} {c.status.lower()}: {c.last_error}" for c in failed))
    taken = {c.actor_id for c in children}
    state.children = [c for c in state.children if c not in taken]
    return children


def running_children(state: BaseState) -> list[str]:
    """Ids of the spawned children still running (or not yet seen finished): `children` minus `spawned`."""
    done = {c.actor_id for c in state.spawned}
    return [c for c in state.children if c not in done]
