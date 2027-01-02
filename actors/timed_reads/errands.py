"""Which probe goes after which wanted market, and when it must leave (pure)."""
import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from actors.timed_reads.board import Want

Coords = dict[str, tuple[int, int]]


@dataclass(frozen=True)
class ProbeAt:
    ship: str
    system: str
    markets: frozenset[str]  # its rotation
    at: str  # where it is, or is flying to
    free_at: datetime  # when it can next set off (arrival, or a queued request's answer)
    speed: int


@dataclass(frozen=True)
class ErrandRules:
    lead: timedelta = timedelta(seconds=60)  # the read is made this long before the moment
    travel_lead: timedelta = timedelta(seconds=45)  # what a departure's requests take
    slack: timedelta = timedelta(seconds=240)  # leave this much early: a probe cannot turn back once it flies
    max_errands: int = 20


def flight_seconds(a: str, b: str, speed: int, coords: Coords) -> float | None:
    """A CRUISE flight; None where a waypoint is unknown."""
    if a == b:
        return 0.0
    if a not in coords or b not in coords or speed <= 0:
        return None
    return round(max(1, round(math.dist(coords[a], coords[b]))) * 25 / speed + 15)


def _arrival(p: ProbeAt, market: str, now: datetime, coords: Coords, rules: ErrandRules) -> datetime | None:
    seconds = flight_seconds(p.at, market, p.speed, coords)
    if seconds is None:
        return None
    set_off = max(now, p.free_at)
    return set_off if p.at == market else set_off + rules.travel_lead + timedelta(seconds=seconds)


def _best(want: Want, probes: list[ProbeAt], now: datetime, coords: Coords,
          rules: ErrandRules) -> tuple[datetime, ProbeAt] | None:
    found = [(eta, want.market not in p.markets, p.ship, p) for p in probes
             if p.system == want.system and (eta := _arrival(p, want.market, now, coords, rules)) is not None]
    if not found:
        return None
    eta, _, _, probe = min(found, key=lambda f: f[:3])
    return eta, probe


def _due(want: Want, eta: datetime, probe: ProbeAt, rules: ErrandRules) -> bool:
    """Whether it must go now to make it, and whether going still helps."""
    if eta > want.by - rules.lead / 2 and not want.required and probe.at != want.market:
        return False  # too late: the next decision's want sends one in time
    return want.by - rules.lead - eta <= rules.slack  # how much later it could leave


def assign(wants: list[Want], probes: list[ProbeAt], coords: Coords, now: datetime,
           rules: ErrandRules, held: dict[str, Want]) -> dict[str, Want]:
    """Probe -> want, soonest wants first; a probe already sent after a market stays on it (`held`)."""
    by_market = {w.market: w for w in wants}
    live = {p.ship: p for p in probes}
    sent = {ship: by_market[w.market] for ship, w in held.items() if ship in live and w.market in by_market}
    for want in wants:
        if len(sent) >= rules.max_errands:
            break
        if any(w.market == want.market for w in sent.values()):
            continue
        best = _best(want, [p for p in probes if p.ship not in sent], now, coords, rules)
        if best is not None and _due(want, *best, rules):
            sent[best[1].ship] = want
    return sent
