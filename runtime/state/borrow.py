"""Lowering a state's live `borrow` count when the operator takes borrowed ships away (`BaseState.cut_borrow`)."""
from collections.abc import Callable
from typing import Any


def cut_field(state: Any, ships: list[str], field: str = "borrow") -> Callable[[], str | None]:
    """A function that lowers `state.<field>` by the number of `ships` (never below 0) and returns "borrow 3 -> 2"."""
    def cut() -> str | None:
        before = getattr(state, field)
        after = max(0, before - len(ships))
        setattr(state, field, after)
        return f"{field} {before} -> {after} (released {', '.join(ships)})" if after != before else None
    return cut
