"""The gates to jump through from one system to another, over the connections HQ knows."""
from scripts.expand.hq import ExpandHq


def system_of(waypoint: str) -> str:
    return waypoint.rsplit("-", 1)[0]


async def gate_path(hq: ExpandHq, start: str, dest: str, known: set[str],
                    read: dict[str, list[str]] | None = None) -> list[str] | None:
    """The gates to jump to in turn (the last is `dest`'s); [] within a system, None if no known way. `read`: the
    connections read so far, shared by a tick's searches so each gate is asked of HQ once."""
    read = {} if read is None else read
    paths, todo = {start: []}, [start]
    while todo and dest not in paths:
        here = todo.pop(0)
        if here not in read:
            read[here] = await hq.connections(here)
        for gate in read[here]:
            there = system_of(gate)
            if there in known and there not in paths:
                paths[there] = [*paths[here], gate]
                todo.append(there)
    return paths.get(dest)
