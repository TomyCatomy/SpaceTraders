"""Pure: how much of the goods a ship keeps aboard its hold may hold (what is beyond it goes by the good's backup)."""


def excess_units(cargo: dict[str, int], hold: list[str], capacity: int, reserve: int) -> dict[str, int]:
    """Units of the `hold` goods aboard beyond what the hold may keep, `capacity` less `reserve` (the room one more
    extraction needs) in all, the goods filling it in `hold` order. Goods with nothing beyond it are not in it."""
    room, out = max(0, capacity - reserve), {}
    for good in hold:
        units = cargo.get(good, 0)
        kept = min(units, room)
        room -= kept
        if units > kept:
            out[good] = units - kept
    return out


WINDOW = 3600.0  # seconds: how far back the largest single extraction yield is measured


def recent_yields(old: list[list[float]], new: list[list[float]], now: float) -> list[list[float]]:
    """The [time, units] yields of `old` and `new` (without repeats) seen in the last hour before `now`."""
    merged = dict.fromkeys((t, u) for t, u in [*old, *new] if t >= now - WINDOW)
    return [[t, u] for t, u in merged]


def max_recent(yields: list[list[float]]) -> int:
    """The largest single yield among `yields` (0: none measured, so the caller falls back to the nominal yield)."""
    return int(max((u for _, u in yields), default=0))
