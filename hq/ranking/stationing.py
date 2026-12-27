"""Keeping the stations filled: which probe stands where, and what the exploration is told it needs."""
import asyncio
from collections import defaultdict

from actors.market_rank import Probe, RankStore, RankWeights, Snapshot, floors, released
from hq.ranking.probes import station
from runtime.supervisor import Supervisor


def _spare(here: list[Probe], market: str, rest: bool) -> Probe | None:
    """A free, unstationed probe to stand at `market`, the one there first; None while taking it would leave the
    system's other markets (`rest`) without any roving probe."""
    rovers = [p for p in here if p.station is None]
    free = [p for p in rovers if p.free and p.queued is None and (p.only is None or market in p.only)]
    if not free or (rest and len(rovers) < 2):
        return None
    return min(free, key=lambda p: (p.at != market, p.ship))


def moves(stations: list[str], probes: list[Probe], systems: dict[str, str], readable: set[str],
          w: RankWeights) -> tuple[list[tuple[Probe, str | None]], dict[str, int]]:
    """(probe -> its new station or None, system -> probes needed)."""
    held = {p.station: p for p in probes if p.station is not None}
    found: list[tuple[Probe, str | None]] = [(p, None) for m, p in held.items() if m not in set(stations) and p.free]
    there: dict[str, list[Probe]] = defaultdict(list)
    for p in probes:
        there[p.system].append(p)
    wanted = released(stations, set(held), w)
    for market in (m for m in wanted if m not in held):
        system = systems[market]
        taken = {p.station for p in there[system]} | {market}
        rest = any(systems[m] == system for m in readable - taken)
        if (probe := _spare(there[system], market, rest)) is not None:
            found.append((probe, market))
            there[system] = [p if p.ship != probe.ship else p._replace(station=market) for p in there[system]]
    return found, floors(wanted, systems, readable)


async def fill(supervisor: Supervisor, store: RankStore, stations: list[str], probes: list[Probe],
               snapshot: Snapshot, w: RankWeights) -> list[Probe]:
    """Station and release probes, store the floors; -> the probes as they are now."""
    systems = {m.symbol: m.system for m in snapshot.markets}
    readable = {m.symbol for m in snapshot.markets if not m.idle}
    changes, floor = moves([m for m in stations if m in systems], probes, systems, readable, w)
    store.save_floor(floor)
    await asyncio.gather(*(station(supervisor, p.key, m, m in snapshot.shipyards) for p, m in changes))
    new = {p.ship: m for p, m in changes}
    return [p if p.ship not in new else
            p._replace(station=new[p.ship], free=new[p.ship] is None, queued=new[p.ship]) for p in probes]
