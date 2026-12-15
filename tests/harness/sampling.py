"""Which requests the crash-replay check crashes at."""
import os
from typing import Literal

Mode = Literal["before", "after"]

# Replaying a crash at every request makes a run quadratic in its length. By default each mode replays at most
# `sample_limit` evenly spread request indexes (the two modes offset from each other, first and last always in);
# `pytest --crash-full` (or CRASH_FULL=1, as CI does) replays every request, both modes.
settings = {"full": os.environ.get("CRASH_FULL", "") not in ("", "0"), "sample_limit": 8}


def crash_points(requests: int, mode: Mode) -> list[int]:
    """The request indexes to crash at in `mode`: all of them when `full` or few, else an even sample."""
    if settings["full"] or requests <= settings["sample_limit"]:
        return list(range(requests))
    limit = settings["sample_limit"]
    shift = 0 if mode == "before" else requests // limit // 2
    points = {min(requests - 1, i * requests // limit + shift) for i in range(limit)}
    return sorted(points | {0, requests - 1} if mode == "before" else points | {requests - 1})
