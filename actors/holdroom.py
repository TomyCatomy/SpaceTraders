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
