"""`copy_state`: the deep copy a step works on, much cheaper than `copy.deepcopy` for state trees."""
import copy
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel

# Immutable leaves are shared, not copied (a step replaces such a value, it cannot change it in place).
_ATOMS = (type(None), bool, int, float, str, bytes, datetime, date, time, timedelta, Decimal, UUID, Enum)


def copy_state(value: Any) -> Any:
    """A deep copy of a state tree: models, lists, dicts, sets and tuples are rebuilt, immutable leaves shared.
    Anything else falls back to `copy.deepcopy`. Unlike deepcopy it keeps no memo, so an object reachable twice
    becomes two copies (states are plain trees, and a stored state loads back that way anyway)."""
    if isinstance(value, _ATOMS):
        return value
    kind = type(value)
    if kind is list:
        return [copy_state(v) for v in value]
    if kind is dict:
        return {k: copy_state(v) for k, v in value.items()}
    if isinstance(value, BaseModel):  # frozen models (e.g. operation records) are shared, like other immutables
        return value if value.model_config.get("frozen") else _copy_model(value)
    if kind is tuple:
        return tuple(copy_state(v) for v in value)
    if kind is set:
        return {copy_state(v) for v in value}
    return copy.deepcopy(value)


def _copy_model(model: BaseModel) -> BaseModel:
    clone = type(model).__new__(type(model))
    state = model.__dict__
    object.__setattr__(clone, "__dict__", {k: copy_state(v) for k, v in state.items()})
    object.__setattr__(clone, "__pydantic_fields_set__", set(model.__pydantic_fields_set__))
    object.__setattr__(clone, "__pydantic_extra__", copy_state(model.__pydantic_extra__))
    object.__setattr__(clone, "__pydantic_private__", copy_state(model.__pydantic_private__))
    return clone
