"""
Helpers for composite actors: actors that run other actors as parts (`Call`s of templates they hold), such as a
SequenceActor or a CyclicalActor. A composite declares its parts through two `BaseState` methods: `pending_parts()`
(templates not started yet) and `done_parts()` (final states of finished parts it keeps). Nothing here knows any
concrete actor.
"""
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

from runtime.state import BaseState, state_from_dict


def load_state(value: Any) -> Any:
    """Validator helper: a stored state (a dict) back to its own state class."""
    return state_from_dict(value) if isinstance(value, dict) else value


def load_states(value: Any) -> Any:
    """Validator helper: a list of stored states back to their own state classes."""
    return [load_state(v) for v in value] if isinstance(value, list) else value


def with_ship(template: BaseState, ship: str | None) -> BaseState:
    """A fresh copy of `template` (new actor id) for `ship`, if it takes one."""
    update: dict[str, Any] = {"actor_id": uuid4().hex}
    if ship is not None and "ship" in type(template).model_fields:
        update["ship"] = ship
    return template.model_copy(deep=True, update=update)


def for_each_part(state: BaseState) -> Iterator[BaseState]:
    """Every node of a tree that may still act: the running sub-actor chain and the templates of parts not started
    yet, recursively. Finished nodes are skipped."""
    seen: set[int] = set()
    stack = [state]
    while stack:
        node = stack.pop()
        if id(node) in seen or node.finished:
            continue
        seen.add(id(node))
        yield node
        if node.sub is not None:
            stack.append(node.sub)
        stack += node.pending_parts()


def result_nodes(state: BaseState) -> Iterator[BaseState]:
    """The finished parts a tree kept (`done_parts`), in order, recursively."""
    for node in state.done_parts():
        yield node
        yield from result_nodes(node)


def history(state: BaseState) -> list[BaseState]:
    """Everything a tree did, in order: its finished parts, then the sub-actor chain (and theirs)."""
    nodes = list(result_nodes(state))
    node = state.sub
    while node is not None:
        nodes.append(node)
        nodes += list(result_nodes(node))
        node = node.sub
    return nodes


def wake(node: BaseState) -> None:
    """Let a waiting node look at once (no-op while it waits for a sub-actor)."""
    if node.sub is None:
        node.awaiting_nudge = False
        node.busy_until = None


def apply_to_parts(kind: type[BaseState], change: Callable[[BaseState], None]) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change that applies `change` to every running node or pending template of `kind`."""
    def apply(state: BaseState) -> None:
        for node in for_each_part(state):
            if isinstance(node, kind):
                change(node)
    return apply
