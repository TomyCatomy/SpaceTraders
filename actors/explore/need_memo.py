"""`probe_need` remembered between decisions for the systems whose markets are all read."""
import time
from typing import Any
from weakref import WeakKeyDictionary

from actors.scout import probe_need, read_through
from actors.scout.tiers import Tiers

KEEP = 3600.0  # seconds  # what a system's markets trade does not change; asked anew now and then all the same

_Key = tuple[str, float, Any]
_MEMOS: WeakKeyDictionary[Any, dict[_Key, tuple[float, int]]] = WeakKeyDictionary()  # per cache reader


class NeedMemo:
    """`probe_need` for one decision. Working it out parses every market of a system, which for hundreds of systems
    took most of a decision. Once every market there is read, only the refresh time and tiers change the answer."""

    def __init__(self, reader: Any, refresh: float, tiers: Tiers | None):
        """`reader`: the cache's, or a decision's snapshot of it (what is remembered belongs to the cache)."""
        self._memo = _MEMOS.setdefault(getattr(reader, "source", reader), {})
        self._now, self._refresh, self._tiers = time.monotonic(), refresh, tiers
        self._tier_key = None if tiers is None else (tiers.default, frozenset(tiers.ages.items()))

    def need(self, reader: Any, system: str) -> int | None:
        key = (system, self._refresh, self._tier_key)
        found = self._memo.get(key)
        if found is not None and self._now - found[0] < KEEP:
            return found[1]
        need = probe_need(reader, system, self._refresh, self._tiers)
        if need is not None and read_through(reader, system):
            self._memo[key] = (self._now, need)
        return need
