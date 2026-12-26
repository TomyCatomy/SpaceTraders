"""The cache as one decision sees it: each query is read once.

A round prices thousands of (yard, destination, jump) combinations; asking the database each time took a minute of
CPU on a live fleet, during which the event loop, and with it every request, stood still."""
from collections.abc import Callable
from functools import cache
from typing import Any


class ReaderSnapshot:
    """Answers as `reader` does; the same call with the same arguments is made only once. Results are shared:
    callers must not change them. Good for one step: nothing here sees later writes."""

    def __init__(self, reader: Any):
        self._reader = reader
        self._made: dict[Any, Any] = {}

    def once(self, key: Any, make: Callable[[], Any]) -> Any:
        """`make()`, made once per `key`: for what is worked out from the map rather than read."""
        if key not in self._made:
            self._made[key] = make()
        return self._made[key]

    def __getattr__(self, name: str) -> Callable | Any:
        value = getattr(self._reader, name)  # AttributeError as the reader's: `hasattr` stays right
        if not callable(value):
            return value
        found = cache(value)
        setattr(self, name, found)  # the next lookup skips __getattr__
        return found
