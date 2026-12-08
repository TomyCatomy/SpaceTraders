"""Shared helpers of the events tests."""
from runtime.events import RuntimeEvent


def drain(sub) -> list[RuntimeEvent]:
    out = []
    while (e := sub.get_nowait()) is not None:
        out.append(e)
    return out
