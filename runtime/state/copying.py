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
# Their exact types, checked inline before recursing: most values are leaves, and a call per leaf was most of the cost.
# Enum classes are added as they are met.
_LEAVES = set(_ATOMS)


def copy_state(value: Any) -> Any:
    """A deep copy of a state tree: models, lists, dicts, sets and tuples are rebuilt, immutable leaves shared.
    Anything else falls back to `copy.deepcopy`. Unlike deepcopy it keeps no memo, so an object reachable twice
    becomes two copies (states are plain trees, and a stored state loads back that way anyway)."""
    kind = type(value)
    if kind in _LEAVES:
        return value
    if kind is list:
        return [v if type(v) in _LEAVES else copy_state(v) for v in value]
    if kind is dict:
        return {k: v if type(v) in _LEAVES else copy_state(v) for k, v in value.items()}
    if isinstance(value, BaseModel):  # frozen models (e.g. operation records) are shared, like other immutables
        return value if value.model_config.get("frozen") else _copy_model(value)
    if isinstance(value, _ATOMS):  # a subclass of a leaf type, e.g. an enum not met before
        _LEAVES.add(kind)
        return value
    if kind is tuple:
        return tuple(copy_state(v) for v in value)
    if kind is set:
        return {copy_state(v) for v in value}
    return copy.deepcopy(value)


def _copy_model(model: BaseModel) -> BaseModel:
    clone = type(model).__new__(type(model))
    fields = {k: v if type(v) in _LEAVES else copy_state(v) for k, v in model.__dict__.items()}
    _set(clone, "__dict__", fields)
    _set(clone, "__pydantic_fields_set__", set(model.__pydantic_fields_set__))
    extra, private = model.__pydantic_extra__, model.__pydantic_private__
    _set(clone, "__pydantic_extra__", None if extra is None else copy_state(extra))
    _set(clone, "__pydantic_private__", None if private is None else copy_state(private))
    return clone


_set = object.__setattr__
