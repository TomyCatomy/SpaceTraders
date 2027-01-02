"""Changing params while an operation runs (`PATCH /operations/{id}`): only those the kind marks `x-live` (pure)."""
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from actors.operations.kinds import POOL_KINDS, KindInfo
from actors.operations.params import live_fields
from runtime.state import BaseState
from runtime.state.members import AllocationError


def checked(kind: KindInfo, patch: dict[str, Any]) -> dict[str, Any]:
    """The values to set, validated by the kind's params model. Raises `bad_params` (422) for a param the kind does
    not have, one that cannot change while it runs, or a value that does not validate."""
    model: type[BaseModel] | None = kind.params
    live = live_fields(model)
    if model is None or not patch:
        raise AllocationError(f"{kind.name} has no params to change")
    for name in patch:
        if name not in model.model_fields:
            raise AllocationError(f"{kind.name} has no param {name!r}")
        if name not in live:
            raise AllocationError(f"param {name!r} cannot change while a {kind.name} runs (live: {sorted(live)})")
    probe = model.model_construct()
    return {name: getattr(model.__pydantic_validator__.validate_assignment(probe, name, value), name)
            for name, value in patch.items()}


def actors_to_change(state: BaseState, lookup: Callable[[str], BaseState | None]) -> list[str]:
    """The actors that hold the params: the operation's own (a pool's template is in it) and a pool's running copies."""
    copies = list(state.running.values()) if state.kind in POOL_KINDS else []
    return [state.actor_id, *(c for c in copies if (found := lookup(c)) is not None and not found.finished)]


def setter(values: dict[str, Any]) -> Callable[[BaseState], None]:
    """A `Supervisor.update` change that sets the values on a state, or on a pool's template, as the state's own field
    validation takes them (seconds become a timedelta)."""
    def apply(state: BaseState) -> None:
        node = state.template if state.kind in POOL_KINDS else state
        for name, value in values.items():
            type(node).__pydantic_validator__.validate_assignment(node, name, value)
        state.params_changed()
    return apply
