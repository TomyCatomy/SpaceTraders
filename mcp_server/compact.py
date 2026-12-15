"""Trimming of HQ's JSON for an agent: no empty fields, no long lists, compact separators."""
import json
from typing import Any

DEFAULT_LIMIT = 25


def dump(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), default=str)


def drop_empty(value: Any) -> Any:
    """Recursively without None, "", [] and {} (False and 0 stay: they say something)."""
    if isinstance(value, dict):
        kept = {k: drop_empty(v) for k, v in value.items()}
        return {k: v for k, v in kept.items() if v is not None and v != "" and v != [] and v != {}}
    if isinstance(value, list):
        return [drop_empty(v) for v in value]
    return value


def cut(items: list[Any], limit: int) -> list[Any]:
    """The first `limit` items, then a "+N more" marker when there are more."""
    if limit <= 0 or len(items) <= limit:
        return items
    return [*items[:limit], f"+{len(items) - limit} more"]


def shrink(value: Any, limit: int = DEFAULT_LIMIT, depth: int = 2) -> Any:
    """Empty fields dropped, and every list within `depth` levels cut to `limit` items."""
    value = drop_empty(value)
    if isinstance(value, list):
        return cut([shrink(v, limit, depth - 1) if depth > 0 else v for v in value], limit)
    if isinstance(value, dict) and depth > 0:
        return {k: shrink(v, limit, depth - 1) for k, v in value.items()}
    return value


def render(value: Any, *, detail: bool = False, limit: int = DEFAULT_LIMIT, shape=None) -> str:
    """`detail`: HQ's JSON as it is. Else `shape(value)` (a per-view reduction) then `shrink`."""
    if detail:
        return dump(value)
    return dump(shrink(shape(value) if shape else value, limit))
